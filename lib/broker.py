"""Broker abstraction for the trading core (Dec 10, 2026).

The execution-side counterpart to lib/instrument.py. An Instrument owns
the market-data side (bars, grid, day close, session, symbol labels); a
Broker owns execution: placing and cancelling orders, attaching TP/SL,
closing, reading positions/orders/fills, and enforcing account state.
A setup resolves to an Instrument (for bars) AND a Broker (for
execution). The future Entry abstraction places orders through a Broker.

Only the monitor's components use this module (Placement, Position, and
bin/place.py through Placement; the checkers never place orders).

Transport is injected: BitunixBroker takes a `signer` callable (a
lib/venue.py VenueClient's bitunix_signer, SSH to hobby-vm
/opt/bitunix/bitunix.py) and IBKRBroker takes `gateway` /
`post_with_reply` callables (the VenueClient's ibkr_gateway wrappers, SSH
to the hobby-vm gateway). The monitor's RunContext passes its per-run
VenueClient's transports (so the run's venue mock travels with the
Broker). Tests inject fake transports (or a fake Broker on the
RunContext); nothing here opens a network connection itself. With no
transport passed, a Broker falls back to `ops.<transport name>` at call
time.

`ops` is the Store, lib/setup.py (pure helpers such as direction_of, stop_of,
find_by_position_id, and the SetupError class), passed in so the order
payloads, guards, and errors stay byte-identical to the pre-Broker code.

Standard library only.
"""

import json
import math
import re
import time

import instrument as instrument_lib  # lib/instrument.py (conid resolver)


# TP/SL trigger types (Tony, Dec 15, 2026): TP fills when the chart
# (last price) touches the level; the stop stays on mark price for
# wick protection. System default, no per-setup field in v1.
TP_STOP_TYPE = "LAST_PRICE"
SL_STOP_TYPE = "MARK_PRICE"


class BrokerPausedError(RuntimeError):
    """Raised when an order would be placed on a paused venue (IBKR while
    the ignore-ibkr flag is set). The monitor skips paused IBKR flows
    upstream, so this is a backstop that should never fire; the Broker
    never re-enables a paused venue."""


class DuplicateClientOrderError(RuntimeError):
    """Bitunix rejected a placement with error 30042 (documented
    duplicate-clientId rejection). Live evidence Dec 13, 2026
    (LTC test step 3): post-fill the venue does NOT deduplicate
    clientId -- re-placing identical terms with the same clientId
    created a real second order, no 30042. Whether a resting
    duplicate is rejected is untested. This signal is therefore
    defense in depth only, never relied on: query-before-retry
    adoption is the guard. If it ever fires, the caller
    reconciles by clientId and adopts, or wedges NEEDS AGENT;
    it never places again under a fresh clientId."""

    code = 30042


def venue_error_code(err):
    """The numeric venue error code carried by an error, or None.
    The Bitunix signer raises RuntimeError with the venue JSON in
    the message ({"code": 30042, ...}); a code present means the
    venue definitively answered, so a non-duplicate code is a
    definitive rejection (no order created), while no code
    (timeout, SSH failure, non-JSON) is ambiguous: the order may
    exist. Placement's failure classification keys on this."""
    if isinstance(err, int):
        return err
    code = getattr(err, "code", None)
    if isinstance(code, int):
        return code
    m = re.search(r'"code"\s*:\s*"?(\d+)', str(err))
    return int(m.group(1)) if m else None


class OrderUnknownError(RuntimeError):
    """The venue cannot say yet whether an order exists (ADR-0035).
    Code 20007 is documented as "Order not found, please try it
    later": the order may exist and only be slow to appear."""
    code = 20007


# The one reading of a venue order status (ADR-0032). Anything not
# listed is "unknown" and the caller stops: it is never read as
# resting (the order may be gone) or gone (it may still fill).
_ORDER_STATES = {
    "bitunix": {"new_": "resting", "part_filled": "partial",
                "filled": "filled", "canceled": "gone",
                "cancelled": "gone", "rejected": "gone"},
    "ibkr": {"submitted": "resting", "presubmitted": "resting",
             "partiallyfilled": "partial", "filled": "filled",
             "cancelled": "gone", "canceled": "gone",
             "cancelled.": "gone", "rejected": "gone"},
}


def order_state(detail, venue):
    """resting | partial | filled | gone | unknown, from an order
    detail. `partial` still rests on the exchange; `gone` may carry
    a partial fill (read the filled quantity)."""
    if not isinstance(detail, dict):
        return "unknown"
    status = detail.get("status")
    if not status and venue == "ibkr":
        status = detail.get("order_status")
    return _ORDER_STATES.get(venue, {}).get(
        str(status or "").lower(), "unknown")


class Position(dict):
    """A unified position, returned by Broker.positions() and
    Broker.find_position_for_entry().

    It IS the venue's raw position row (a dict subclass), so code that
    reads raw venue keys (positionId, avgOpenPrice, qty, unrealizedPNL,
    leverage, marginMode) keeps reading exactly what it read before, and
    it carries the unified attributes:
    symbol, venue, side ('long'/'short'), qty, entry_price, current_price,
    unrealized, leverage, margin_mode, position_id.
    Bitunix: built from the get_pending_positions row. IBKR: built from a
    scoped portfolio position row (account/symbol/contract), never the
    venue-wide ledger total (Batch G item 22)."""

    def __init__(self, raw=None, *, symbol=None, venue=None, side=None,
                 qty=None, entry_price=None, current_price=None,
                 unrealized=None, leverage=None, margin_mode=None,
                 position_id=None):
        super().__init__(raw or {})
        self.symbol = symbol
        self.venue = venue
        self.side = side
        self.qty = qty
        self.entry_price = entry_price
        self.current_price = current_price
        self.unrealized = unrealized
        self.leverage = leverage
        self.margin_mode = margin_mode
        self.position_id = position_id

    @staticmethod
    def _num(v):
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _derived_mark(side, qty, entry_price, unrealized):
        """Mark price derived from the venue's own unrealized P&L:
        long unrealized = (mark - entry) x qty, short the mirror.
        The live get_pending_positions row carries no markPrice
        field (Dec 15, 2026 live failure: reading one invented by
        the fakes made every in-trade stop edit refuse). Derived is
        the only code path, so a future venue field cannot split
        behavior; the value is mark by construction, matching the
        MARK_PRICE TP/SL trigger. Any unusable input (unknown side,
        qty zero/missing, entry or unrealized missing/non-numeric/
        non-finite, derived mark non-positive) returns None and
        callers fail loud, never an entry fallback."""
        if side not in ("long", "short"):
            return None
        if qty is None or entry_price is None or unrealized is None:
            return None
        if not all(math.isfinite(v)
                   for v in (qty, entry_price, unrealized)):
            return None
        if qty <= 0:
            return None
        if side == "long":
            mark = entry_price + unrealized / qty
        else:
            mark = entry_price - unrealized / qty
        if not math.isfinite(mark) or mark <= 0:
            return None
        return mark

    @classmethod
    def from_bitunix(cls, row):
        row = row if isinstance(row, dict) else {}
        side = (row.get("side") or "").upper()
        unreal = row.get("unrealizedPNL", row.get("unrealizedPnl"))
        pid = row.get("positionId")
        side = {"BUY": "long", "SELL": "short"}.get(side)
        qty = cls._num(row.get("qty"))
        entry_price = cls._num(row.get("avgOpenPrice"))
        unrealized = cls._num(unreal)
        return cls(row, symbol=row.get("symbol"), venue="bitunix",
                   side=side,
                   qty=qty,
                   entry_price=entry_price,
                   current_price=cls._derived_mark(
                       side, qty, entry_price, unrealized),
                   unrealized=unrealized,
                   leverage=row.get("leverage"),
                   margin_mode=row.get("marginMode"),
                   position_id=str(pid) if pid is not None else None)

    @classmethod
    def from_ibkr_ledger(cls, ledger, symbol=None):
        ledger = ledger if isinstance(ledger, dict) else {}
        return cls(ledger, symbol=symbol, venue="ibkr",
                   unrealized=cls._num(ledger.get("unrealizedpnl")))

    @classmethod
    def from_ibkr_row(cls, row, symbol=None):
        """A scoped IBKR portfolio position row (Batch G item 22):
        one contract's position in one account, never the
        venue-wide ledger total."""
        row = row if isinstance(row, dict) else {}
        qty = cls._num(row.get("position", row.get("qty")))
        return cls(row, symbol=symbol or row.get("ticker")
                   or row.get("symbol"), venue="ibkr",
                   side=("long" if qty is not None and qty > 0
                         else "short" if qty is not None and qty < 0
                         else None),
                   qty=abs(qty) if qty is not None else None,
                   entry_price=cls._num(row.get("avgPrice",
                                                row.get("avgCost"))),
                   current_price=cls._num(row.get("mktPrice")),
                   unrealized=cls._num(row.get(
                       "unrealizedPnl", row.get("unrealizedpnl"))),
                   position_id=(str(row["conid"])
                                if row.get("conid") is not None
                                else None))


class Broker:
    """Execution operations for one venue. Subclasses implement them; the
    method names are the required interface (tests pin them)."""

    venue = None

    def __init__(self, ops, instrument=None):
        self.ops = ops
        self.instrument = instrument

    # --- Orders ---
    # Placement return shape: Bitunix returns the entry order id (its
    # TP/SL ride on that order); IBKR returns (entry_order_id,
    # tp_order_id, stop_order_id) because its bracket legs are separate
    # child orders. Placement.split_entry_result normalizes both to the
    # 3-tuple callers unpack.
    def place_market(self, ctx, setup, client_id=None):
        raise NotImplementedError

    def place_limit(self, ctx, setup, price, qty=None, client_id=None):
        raise NotImplementedError

    def cancel_order(self, ctx, setup, order_id, reason):
        raise NotImplementedError

    def cancel_tpsl(self, ctx, setup):
        raise NotImplementedError

    def place_tpsl(self, ctx, setup, target, stop, qty):
        raise NotImplementedError

    def close_market(self, ctx, setup, position_id, qty):
        raise NotImplementedError

    # --- Positions ---
    def positions(self, symbol=None, ctx=None):
        raise NotImplementedError

    def find_position_for_entry(self, setup, qty=None):
        raise NotImplementedError

    def order_detail(self, order_id):
        raise NotImplementedError

    # --- Fills ---
    def read_close_fill(self, ctx, setup, close_order_id):
        raise NotImplementedError

    # --- Account state ---
    def ensure_account(self, ctx, setup):
        raise NotImplementedError

    def account_id(self, ctx):
        raise NotImplementedError


# --- Bitunix -----------------------------------------------------------------

# A position's ctime was within 260ms of its order's fill live
# (Dec 13, 2026); this leaves room for a fill in several pieces.
FILL_TO_OPEN_SECONDS = 10


class BitunixBroker(Broker):
    """Bitunix futures: signer-based (SSH to hobby-vm), HEDGE mode, closes
    bind to positionId, TP/SL via tpPrice/slPrice fields on the entry
    order, account state = leverage/margin mode (setup-level wins per
    field, else the global 5x Cross default), close fill via history
    positions (closePrice + realizedPNL)."""

    venue = "bitunix"

    def __init__(self, ops, instrument=None, signer=None):
        super().__init__(ops, instrument)
        # Default transport (no signer injected): ops.bitunix_signer,
        # resolved at call time. The monitor always injects its run's
        # VenueClient signer.
        self.signer = signer or (lambda *a, **k: ops.bitunix_signer(*a, **k))

    # --- raw reads ---
    @staticmethod
    def _rows(d, what):
        """The `data` list of a signer response, or raise (Batch F
        item 19): an unexpected shape is never an empty list. A
        malformed read masquerading as "nothing there" reconciles
        closes that never happened and verifies cancels that never
        took; a legitimately empty list still returns []."""
        data = d.get("data") if isinstance(d, dict) else None
        if not isinstance(data, list) \
                or not all(isinstance(r, dict) for r in data):
            raise RuntimeError("%s returned unexpected shape: %s"
                               % (what, json.dumps(d)[:200]))
        return data

    @staticmethod
    def _check_total(data, rows, what, fields=("total",)):
        """Cross-check a list response's reported total against the
        rows actually returned; any mismatch raises (truncation or
        inconsistency is never silently partial). The venue reports
        totals as strings (live Dec 13: data.total "1"), so numeric
        strings parse; a present-but-unparseable total is itself an
        unexpected shape and raises. Absent total: nothing to check
        (the caller already validated the row list shape)."""
        for field in fields:
            if field not in data or data[field] is None:
                continue
            raw = data[field]
            total = None
            if isinstance(raw, bool):
                total = None
            elif isinstance(raw, int):
                total = raw
            elif isinstance(raw, float) and raw.is_integer():
                total = int(raw)
            elif isinstance(raw, str) and raw.strip().isdigit():
                total = int(raw.strip())
            if total is None or total != len(rows):
                raise RuntimeError(
                    "%s total %r does not match %d returned rows; "
                    "truncated or inconsistent page, refusing to "
                    "reconcile from a partial read (NEEDS AGENT)"
                    % (what, raw, len(rows)))

    def _positions_raw(self, symbol=None):
        params = {}
        if symbol:
            params["symbol"] = symbol
        d = self.signer("GET", "/api/v1/futures/position/get_pending_positions",
                        params=params)
        return self._rows(d, "get_pending_positions")

    def positions(self, symbol=None, ctx=None):
        """Pending positions, as Position objects (raw rows preserved)."""
        return [Position.from_bitunix(p)
                for p in self._positions_raw(symbol)]

    def order_detail(self, order_id):
        d = self.signer("GET", "/api/v1/futures/trade/get_order_detail",
                        params={"orderId": order_id})
        data = d.get("data") if isinstance(d, dict) else None
        if isinstance(data, dict):
            return data
        raise RuntimeError("get_order_detail returned unexpected shape: %s"
                           % json.dumps(d)[:200])

    def order_by_client_id(self, symbol, client_id):
        """The order placed with this clientId, or None when the
        venue definitively has none (Batch D reconciliation).
        Live-verified Dec 13, 2026 (LTC test steps 1-2): place_order
        accepts clientId, and get_pending_orders with a clientId
        query returns exactly the resting order under
        data.orderList with data.total as a string, clientId echoed
        in the row. The earlier data.list / data.orders / bare-list
        shapes were guesses with no live evidence and are no longer
        accepted; anything but the proven shape raises. Still
        unverified: get_order_detail by clientId (the filled /
        cancelled fallback below) and its not-found error shape,
        so the fallback is strict: only an explicit not-found
        error reads as absent, an empty success payload raises
        (it proves nothing), and a detail row must carry the
        queried clientId exactly. Pending is queried first (a
        resting replacement), then order detail (a filled or
        cancelled one). The venue does not deduplicate clientId
        (live Dec 13 post-fill), so this query is the only guard
        before a re-place: None requires definitive not-found
        from BOTH reads. Any divergence fails loud: an
        unexpected shape, a total that does not match the rows,
        a row without the queried clientId, more than one
        distinct order for the clientId, or a query error that
        does not read as not-found raises RuntimeError, and the
        caller flags NEEDS AGENT and places nothing. Code 20007
        ("not found, try later") is one of those: it raises
        OrderUnknownError, never None (ADR-0035)."""
        d = self.signer("GET", "/api/v1/futures/trade/get_pending_orders",
                        params={"symbol": symbol, "clientId": client_id})
        data = d.get("data") if isinstance(d, dict) else None
        rows = data.get("orderList") if isinstance(data, dict) else None
        if not isinstance(rows, list) \
                or not all(isinstance(r, dict) for r in rows):
            raise RuntimeError(
                "get_pending_orders returned unexpected shape: %s"
                % json.dumps(d)[:200])
        self._check_total(data, rows, "get_pending_orders")
        matches = []
        for row in rows:
            row_client = row.get("clientId")
            if row_client is None \
                    or str(row_client) != str(client_id):
                raise RuntimeError(
                    "get_pending_orders by clientId %s returned a "
                    "row with clientId %r; ambiguous attribution "
                    "(NEEDS AGENT)" % (client_id, row_client))
            matches.append(row)
        order_ids = {str(r.get("orderId") or r.get("id"))
                     for r in matches if r.get("orderId") or r.get("id")}
        if len(order_ids) > 1:
            raise RuntimeError(
                "clientId %s matches multiple pending orders %s; "
                "ambiguous" % (client_id, sorted(order_ids)))
        if matches and not order_ids:
            raise RuntimeError(
                "get_pending_orders by clientId %s returned a row "
                "with no orderId; cannot adopt (NEEDS AGENT)"
                % client_id)
        if matches:
            return matches[0]
        try:
            d = self.signer(
                "GET", "/api/v1/futures/trade/get_order_detail",
                params={"clientId": client_id})
        except RuntimeError as e:
            if getattr(e, "not_from_venue", False):
                raise
            text = str(e).lower()
            if venue_error_code(e) == OrderUnknownError.code:
                raise OrderUnknownError(
                    "the venue cannot say yet whether the order with "
                    "clientId %s exists: %s" % (client_id, str(e)[:200]))
            if venue_error_code(e) == 404 or any(
                    marker in text for marker in (
                        "not found", "no order", "does not exist",
                        "not exist")):
                return None
            raise
        data = d.get("data") if isinstance(d, dict) else None
        if isinstance(data, dict) and (data.get("orderId")
                                       or data.get("id")):
            row_client = data.get("clientId")
            if row_client is None \
                    or str(row_client) != str(client_id):
                raise RuntimeError(
                    "get_order_detail by clientId %s returned "
                    "clientId %r; ambiguous attribution "
                    "(NEEDS AGENT)" % (client_id, row_client))
            return data
        # An empty success payload is not definitive not-found:
        # the detail-by-clientId shape is unverified, and reading
        # absence into it could re-place over a filled order the
        # venue does not deduplicate. Only the explicit
        # not-found error above returns None.
        raise RuntimeError(
            "get_order_detail by clientId returned unexpected "
            "shape: %s" % json.dumps(d)[:200])

    def pending_orders(self, symbol=None):
        """Resting entry orders (kill switch attribution read).
        Same proven shape as order_by_client_id's pending query:
        data.orderList rows with data.total; anything else raises,
        never [] (a partial read could hide a resting order the
        kill switch must cancel or refuse over). Symbol omitted
        reads account-wide; a venue error there fails the caller
        closed rather than guessing per-symbol coverage."""
        params = {}
        if symbol:
            params["symbol"] = symbol
        d = self.signer("GET", "/api/v1/futures/trade/get_pending_orders",
                        params=params)
        data = d.get("data") if isinstance(d, dict) else None
        rows = data.get("orderList") if isinstance(data, dict) else None
        if not isinstance(rows, list) \
                or not all(isinstance(r, dict) for r in rows):
            raise RuntimeError(
                "get_pending_orders returned unexpected shape: %s"
                % json.dumps(d)[:200])
        self._check_total(data, rows, "get_pending_orders")
        return rows

    def pending_tpsl(self, symbol):
        d = self.signer("GET", "/api/v1/futures/tpsl/get_pending_orders",
                        params={"symbol": symbol})
        return self._rows(d, "tpsl/get_pending_orders")

    def history_positions(self, symbol, ctx=None, setup_id=None):
        """Closed positions for a symbol (the reconcile source): each with
        positionId, closePrice, realizedPNL (venue-reported, net
        of fees and funding: gross - fee + funding, live-verified
        Dec 13, 2026). Unexpected shape raises, never []
        (Batch F item 19). Pagination is likewise unverified: this
        sends one request with no page parameters (param names are
        not documented in the repo, never guessed), so a response
        carrying a total/count larger than the returned list is
        truncated and raises instead of silently returning a
        partial page a close may have aged off. Totals may arrive
        as strings (the venue's house shape, live Dec 13 on
        get_pending_orders: data.total "1"); _check_total parses
        numeric strings and raises on any mismatch, where the
        earlier int-only check silently passed a string total.
        Duplicate rows for
        one positionId with differing closePrice/realizedPNL are
        ambiguous and raise; identical duplicates pass.

        With ctx, the attempt is logged with the row count and the
        reported total (Dec 18, 2026): the 16:01 ETH close missed
        history at 9 rows and reconciled next run, and only the
        total distinguishes API lag (total equals rows, the close
        not yet in history) from truncation (total above rows,
        which _check_total already wedges on). An absent total
        logs as pagination unverified, never as proof."""
        d = self.signer("GET",
                        "/api/v1/futures/position/get_history_positions",
                        params={"symbol": symbol})
        data = d.get("data") if isinstance(d, dict) else None
        lst = data.get("positionList") if isinstance(data, dict) else None
        if not isinstance(lst, list) \
                or not all(isinstance(r, dict) for r in lst):
            if ctx is not None:
                ctx.log("%s: history reconcile %s: unexpected shape, "
                        "no rows readable" % (setup_id, symbol))
            raise RuntimeError(
                "get_history_positions returned unexpected shape: %s"
                % json.dumps(d)[:200])
        reported = None
        for field in ("total", "count", "totalCount", "total_count"):
            if data.get(field) is not None:
                reported = data[field]
                break
        if ctx is not None:
            ctx.log("%s: history reconcile %s: %d rows returned, "
                    "reported total %s"
                    % (setup_id, symbol, len(lst),
                       repr(reported) if reported is not None
                       else "absent (pagination unverified)"))
        self._check_total(
            data, lst, "get_history_positions",
            fields=("total", "count", "totalCount", "total_count"))
        seen = {}
        for row in lst:
            pid = row.get("positionId")
            if pid is None or pid == "":
                continue
            key = str(pid)
            signature = (row.get("closePrice"),
                         row.get("realizedPNL"))
            if key in seen and seen[key] != signature:
                raise RuntimeError(
                    "get_history_positions has duplicate rows for "
                    "position %s with differing closePrice/"
                    "realizedPNL %r vs %r; ambiguous close "
                    "(NEEDS AGENT)" % (key, seen[key], signature))
            seen[key] = signature
        return lst

    # --- position matching ---
    def closed_position_for_fill(self, setup, qty, filled_at, since=None):
        """The history row of the position an entry order opened, when
        it closed before any run saw it open (ADR-0035). There is no
        positionId to go by, so all of these must hold: symbol, side,
        largest quantity equal to the fill, and opened within
        FILL_TO_OPEN_SECONDS of it. `since` starts the window earlier,
        for a cancelled limit that filled at an unknown time up to
        `filled_at` (ADR-0038). A missing or unreadable field never
        matches. None on zero or several matches: never guess."""
        want = (("BUY", "LONG") if self.ops.direction_of(setup) == "long"
                else ("SELL", "SHORT"))
        first = (since or filled_at).timestamp()
        found = {}
        for row in self.history_positions(setup["symbol"]):
            try:
                held = float(row["maxQty"])
                opened = float(row["ctime"]) / 1000.0
            except (KeyError, TypeError, ValueError):
                continue
            if row.get("positionId") \
                    and row.get("symbol") == setup["symbol"] \
                    and str(row.get("side") or "").upper() in want \
                    and abs(held - qty) <= 1e-9 \
                    and first - FILL_TO_OPEN_SECONDS <= opened \
                    <= filled_at.timestamp() + FILL_TO_OPEN_SECONDS:
                found[str(row["positionId"])] = row
        return next(iter(found.values())) if len(found) == 1 else None

    def position_matches(self, setup, p, qty=None):
        """True if position p matches this setup: symbol + side +
        qty + positionId, all present (Batch F item 19). Side-only
        attribution adopted an unrelated same-side position as this
        setup's fill; a missing symbol/qty/positionId on the row,
        or a qty that does not parse, never matches. A recorded
        setup position_id must equal the row's. `qty` overrides
        the setup size (a partial fill's position is smaller than
        the setup size; Batch A item 5)."""
        if not isinstance(p, dict):
            return False
        if not p.get("positionId"):
            return False
        if setup.get("position_id") and \
                str(p["positionId"]) != str(setup["position_id"]):
            return False
        if p.get("symbol") != setup.get("symbol"):
            return False
        direction = self.ops.direction_of(setup)
        want_side = "BUY" if direction == "long" else "SELL"
        pside = str(p.get("side") or "").upper()
        if pside != want_side:
            return False
        size = setup.get("size") if qty is None else qty
        if size is None or p.get("qty") is None:
            return False
        try:
            return abs(float(p["qty"]) - float(size)) <= 1e-9
        except (TypeError, ValueError):
            return False

    def find_position_for_entry(self, setup, qty=None):
        """The position an entry order just opened: pending positions for
        the symbol matched by side + qty (never positions[0]). None if zero
        or more than one match (ambiguous: do not guess) or the read
        fails. `qty` overrides the setup size for a partial fill."""
        try:
            positions = self.positions(setup["symbol"])
        except RuntimeError:
            return None
        matches = [p for p in positions
                   if self.position_matches(setup, p, qty=qty)]
        if len(matches) == 1:
            return matches[0]
        return None

    # --- orders ---
    def _place(self, ctx, setup, data, desc, what="place_order"):
        """Submit one order and log the action (Dec 18, 2026): the
        submission line lands before the venue call and the response
        line names the venue order id, so a close whose fill read
        then fails is still accountable from the run log alone (the
        Dec 18 16:01 ETH exit close was indistinguishable from
        arriving to find the position flat)."""
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return None
        sid = setup.get("id")
        ctx.log("%s: submitting %s%s" % (
            sid, desc,
            ", clientId %s" % data["clientId"]
            if data.get("clientId") else ""))
        try:
            resp = self.signer("POST", "/api/v1/futures/trade/place_order",
                               data=data)
        except RuntimeError as e:
            ctx.log("%s: %s submission failed: %s"
                    % (sid, what, str(e)[:300]))
            if venue_error_code(e) == DuplicateClientOrderError.code:
                raise DuplicateClientOrderError(
                    "duplicate clientId %s: %s"
                    % (data.get("clientId"), str(e)[:200]))
            raise
        if isinstance(resp, dict) \
                and venue_error_code(resp.get("code")) == \
                DuplicateClientOrderError.code:
            ctx.log("%s: %s submission returned duplicate clientId %s"
                    % (sid, what, data.get("clientId")))
            raise DuplicateClientOrderError(
                "duplicate clientId %s: %s"
                % (data.get("clientId"), json.dumps(resp)[:200]))
        data_out = resp.get("data") if isinstance(resp, dict) else None
        oid = (data_out or {}).get("orderId") if isinstance(data_out, dict) else None
        if not oid:
            ctx.log("%s: %s submission returned no orderId: %s"
                    % (sid, what, json.dumps(resp)[:300]))
            raise RuntimeError("%s returned no orderId: %s"
                               % (what, json.dumps(resp)[:300]))
        ctx.log("%s: %s accepted by venue, order id %s"
                % (sid, what, oid))
        return str(oid)

    def _attach_tpsl(self, setup, data):
        if setup.get("target") is not None:
            data["tpPrice"] = str(setup["target"])
            data["tpStopType"] = TP_STOP_TYPE
            data["tpOrderType"] = "MARKET"
        stop = self.ops.stop_of(setup)
        if stop is not None:
            data["slPrice"] = str(stop)
            data["slStopType"] = SL_STOP_TYPE
            data["slOrderType"] = "MARKET"
        return stop

    def place_market(self, ctx, setup, client_id=None):
        """Market entry (§5): side = direction, tradeSide OPEN, orderType
        MARKET, qty = size, TP/SL attached via tpPrice/slPrice. A
        client_id (Batch D write-ahead intent) rides as clientId so
        a lost response reconciles by query instead of re-placing."""
        symbol = setup["symbol"]
        direction = self.ops.direction_of(setup)
        data = {"symbol": symbol,
                "side": "BUY" if direction == "long" else "SELL",
                "tradeSide": "OPEN", "orderType": "MARKET",
                "qty": str(setup.get("size"))}
        if client_id:
            data["clientId"] = client_id
        stop = self._attach_tpsl(setup, data)
        desc = ("place market order: %s %s %s, TP %s, stop %s"
                % (data["side"], setup.get("size"), symbol,
                   setup.get("target"), stop))
        oid = self._place(ctx, setup, data, desc)
        return "dry-run-order" if oid is None else oid

    def place_limit(self, ctx, setup, price, qty=None, client_id=None):
        """Limit entry (§5) at `price` (REQUIRED; no default), effect GTC,
        TP/SL attached via tpPrice/slPrice. `qty` overrides the setup
        size (no caller does since ADR-0038 ended remainder orders);
        None means the full setup size. A client_id (Batch D
        write-ahead intent) rides as clientId."""
        self.ops.require_positive_limit_price(price)
        symbol = setup["symbol"]
        direction = self.ops.direction_of(setup)
        q = setup.get("size") if qty is None else qty
        data = {"symbol": symbol,
                "side": "BUY" if direction == "long" else "SELL",
                "tradeSide": "OPEN", "orderType": "LIMIT",
                "price": str(price), "qty": str(q),
                "effect": "GTC"}
        if client_id:
            data["clientId"] = client_id
        stop = self._attach_tpsl(setup, data)
        desc = ("place limit order: %s %s %s @ %s GTC, TP %s, stop %s"
                % (data["side"], q, symbol,
                   price, setup.get("target"), stop))
        oid = self._place(ctx, setup, data, desc)
        return "dry-run-order" if oid is None else oid

    def close_market(self, ctx, setup, position_id, qty):
        """Market close (§5): side = the POSITION side, tradeSide CLOSE,
        orderType MARKET, qty, positionId."""
        symbol = setup["symbol"]
        direction = self.ops.direction_of(setup)
        data = {"symbol": symbol, "side": self.ops.position_side(direction),
                "tradeSide": "CLOSE", "orderType": "MARKET",
                "qty": str(qty), "positionId": str(position_id)}
        desc = ("close position: market close %s %s (position side %s, "
                "positionId %s)" % (qty, symbol, data["side"], position_id))
        oid = self._place(ctx, setup, data, desc, what="close order")
        return "dry-run-close" if oid is None else oid

    def cancel_order(self, ctx, setup, order_id, reason):
        """Cancel (§5) and verify by re-reading the order detail (it
        must read gone, order_state). Returns True on a verified
        cancel; None in dry-run (nothing was sent)."""
        desc = "cancel order %s (%s)" % (order_id, reason)
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return None
        self.signer("POST", "/api/v1/futures/trade/cancel_orders",
                    data={"symbol": setup["symbol"],
                          "orderList": [{"orderId": str(order_id)}]})
        detail = self.order_detail(order_id)
        if order_state(detail, self.venue) != "gone":
            raise RuntimeError("cancel did not take: order %s status %s"
                               % (order_id, detail.get("status")))
        return True

    def cancel_tpsl_order(self, ctx, setup, order_id):
        """Cancel one pending TP/SL order via the TPSL endpoint (§5) and
        verify by re-reading the pending TP/SL list (the id must be gone).
        The trade cancel endpoint does not take TPSL ids: a TPSL cancel
        is POST /api/v1/futures/tpsl/cancel_order with {symbol, orderId}.
        A successful response does not guarantee the cancel took (docs say
        so explicitly), hence the re-read. Returns True on a verified
        cancel; None in dry-run (nothing was sent)."""
        desc = "cancel TP/SL order %s (TP/SL cancel on exit)" % order_id
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return None
        self.signer("POST", "/api/v1/futures/tpsl/cancel_order",
                    data={"symbol": setup["symbol"],
                          "orderId": str(order_id)})
        remaining = self.pending_tpsl(setup["symbol"])
        still = [o for o in remaining
                 if str(o.get("id") or o.get("orderId") or "")
                 == str(order_id)]
        if still:
            raise RuntimeError("TP/SL cancel did not take: order %s still "
                               "pending" % order_id)
        return True

    def cancel_tpsl(self, ctx, setup):
        """Cancel the pending TP/SL orders bound to THIS setup's
        position on an exit (a safety net: the TP is bound to the
        position). Scoped by positionId, mirroring the edit path's
        reconcile_tpsl (Batch A item 1): rows for other positions
        (the opposite hedge leg) and unattributed rows (no
        positionId) are never touched, because a symbol-wide cancel
        strips the hedge leg's TP/stop and leaves it naked. Without
        a recorded position_id the rows cannot be attributed, so
        refuse (NEEDS AGENT) instead of cancelling symbol-wide.
        Rows carry the id in `id` (the pending list has no `orderId`
        field; `orderId` is kept as a fallback)."""
        pid = setup.get("position_id")
        if not pid:
            raise self.ops.SetupError(
                "cannot cancel TP/SL for %s: no position_id recorded; "
                "refusing a symbol-wide cancel that could strip the "
                "opposite hedge leg (NEEDS AGENT)" % setup.get("id"))
        for o in self.pending_tpsl(setup["symbol"]):
            if not isinstance(o, dict) or not o:
                continue
            row_pid = o.get("positionId")
            if row_pid is None or str(row_pid) != str(pid):
                continue
            oid = o.get("id") or o.get("orderId")
            if oid:
                self.cancel_tpsl_order(ctx, setup, oid)

    def place_tpsl(self, ctx, setup, target, stop, qty):
        """Attach TP/SL to the open position after the fact (the edit
        CLI's TP/SL move, Dec 11): POST /api/v1/futures/tpsl/place_order
        with the positionId and the same tp*/sl* field set the entry
        order carries, plus tpQty/slQty (the pending rows carry them).
        At least one of target/stop is set; the caller verifies by
        re-reading pending TPSL, because a success response does not
        guarantee the order rests. Returns the response order id when
        one is carried, else None; None in dry-run (nothing sent)."""
        data = {"symbol": setup["symbol"],
                "positionId": str(setup["position_id"])}
        if target is not None:
            data["tpPrice"] = str(target)
            data["tpStopType"] = TP_STOP_TYPE
            data["tpOrderType"] = "MARKET"
            data["tpQty"] = str(qty)
        if stop is not None:
            data["slPrice"] = str(stop)
            data["slStopType"] = SL_STOP_TYPE
            data["slOrderType"] = "MARKET"
            data["slQty"] = str(qty)
        desc = ("place TP/SL: %s position %s, TP %s, stop %s, qty %s"
                % (setup["symbol"], setup["position_id"], target, stop,
                   qty))
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return None
        resp = self.signer("POST", "/api/v1/futures/tpsl/place_order",
                           data=data)
        data_out = resp.get("data") if isinstance(resp, dict) else None
        oid = (data_out or {}).get("orderId") \
            if isinstance(data_out, dict) else None
        return str(oid) if oid else None

    # --- fills ---
    def read_close_fill(self, ctx, setup, close_order_id):
        """The fill for a monitor-placed market close: the close order's
        avgPrice (fast), overridden by the history position's closePrice and
        venue-reported realizedPNL (net of fees/funding, live-verified
        Dec 13, 2026).
        Returns (fill, realized_or_None). Never the spot close.

        Fail loud (Batch H P2): the final fill must be finite and
        positive and realized finite, or SetupError and the close
        is not recorded (next run reconciles from history, the
        position being gone). With a recorded position_id, a
        history miss/error/missing field also raises instead of
        silently falling back to a computed gross realized in the
        same field the reconcile path fills with venue-reported
        P&L. Without a position_id there is no history row to
        find, so the avgPrice fill stands with realized None."""
        fill = None
        try:
            detail = self.order_detail(close_order_id)
            if (order_state(detail, self.venue) == "filled"
                    and detail.get("avgPrice") is not None):
                fill = float(detail["avgPrice"])
        except (RuntimeError, ValueError, TypeError):
            fill = None
        realized = None
        if setup.get("position_id"):
            ctx.log("%s: reading close fill for close order %s, "
                    "position %s"
                    % (setup.get("id"), close_order_id,
                       setup.get("position_id")))
            try:
                hist = self.history_positions(
                    setup["symbol"], ctx=ctx,
                    setup_id=setup.get("id"))
            except RuntimeError as e:
                ctx.log("%s: history reconcile failed for close "
                        "order %s: %s"
                        % (setup.get("id"), close_order_id, e))
                raise self.ops.SetupError(
                    "could not read history for close order %s "
                    "(%s); close NOT recorded, will reconcile from "
                    "history next run (NEEDS AGENT)"
                    % (close_order_id, e))
            rec = self.ops.find_by_position_id(
                hist, setup.get("position_id"))
            if rec is None:
                ctx.log("%s: history reconcile: position %s not "
                        "found in %d rows; close order %s fill "
                        "unrecorded, reconcile next run"
                        % (setup.get("id"), setup.get("position_id"),
                           len(hist), close_order_id))
                raise self.ops.SetupError(
                    "position %s not in history yet (%d rows "
                    "returned; a truncated page is possible, "
                    "pagination unverified); close NOT recorded, "
                    "will reconcile next run (NEEDS AGENT)"
                    % (setup.get("position_id"), len(hist)))
            ctx.log("%s: history reconcile: position %s found in "
                    "%d rows, closePrice %s, realizedPNL %s"
                    % (setup.get("id"), setup.get("position_id"),
                       len(hist), rec.get("closePrice"),
                       rec.get("realizedPNL")))
            if rec.get("closePrice") is None \
                    or rec.get("realizedPNL") is None:
                raise self.ops.SetupError(
                    "history record for position %s has no "
                    "closePrice/realizedPNL: %s; close NOT "
                    "recorded (NEEDS AGENT)"
                    % (setup.get("position_id"), rec))
            fill = self.ops.require_positive_fill(
                rec["closePrice"], "history close")
            realized = round(self.ops.require_finite_realized(
                rec["realizedPNL"], "history close"), 2)
        if fill is None:
            raise self.ops.SetupError(
                "could not read the fill for close order %s; "
                "will reconcile from history next run" % close_order_id)
        return self.ops.require_positive_fill(fill, "close"), realized

    # --- account ---
    def ensure_account(self, ctx, setup):
        """Leverage / margin mode, set only the values that differ,
        verified by re-read (Batch F item 20). The setup's declared
        value wins per field, else the global default
        (ctx.bitunix_defaults, the 5x Cross default); neither ->
        the account is read (the guard step) and nothing is set.

        Fail closed: a set that fails for any reason (including a
        position/order open on the symbol), or a re-read that does
        not show the wanted values, raises SetupError and no order
        is placed at whatever leverage the account happens to be
        in. Leverage/margin are per-symbol account state, so a
        change is also refused while any position is live on the
        symbol: a new setup never mutates a live position's
        leverage from under it."""
        SetupError = self.ops.SetupError
        symbol = setup["symbol"]
        defaults = getattr(ctx, "bitunix_defaults", None) or {}
        want_lev = setup.get("leverage")
        if want_lev is None:
            want_lev = defaults.get("leverage")
        want_mode = setup.get("margin_mode")
        if want_mode is None:
            want_mode = defaults.get("margin_mode")
        def read_state():
            try:
                cur = self.signer(
                    "GET",
                    "/api/v1/futures/account/get_leverage_margin_mode",
                    params={"symbol": symbol, "marginCoin": "USDT"})
            except RuntimeError as e:
                raise SetupError(
                    "could not read leverage/margin mode: %s" % e)
            data = cur.get("data") if isinstance(cur, dict) else None
            if not isinstance(data, dict):
                raise SetupError(
                    "leverage/margin mode returned unexpected shape")
            return data

        def lev_differs(data):
            if want_lev is None:
                return False
            try:
                return float(data.get("leverage")) != float(want_lev)
            except (TypeError, ValueError):
                return True

        def mode_differs(data):
            return want_mode is not None \
                and data.get("marginMode") != want_mode

        data = read_state()
        if want_lev is None and want_mode is None:
            return
        if not lev_differs(data) and not mode_differs(data):
            return
        # Dry-run must not mutate live account state: record the
        # change the run WOULD make instead of POSTing it (Item 5).
        if ctx.dry_run:
            if mode_differs(data):
                ctx.would(setup["id"],
                          "set margin mode to %s" % want_mode)
            if lev_differs(data):
                ctx.would(setup["id"], "set leverage to %s" % want_lev)
            return
        # A live position on the symbol keeps its leverage/margin:
        # refuse the change (and therefore the entry) rather than
        # mutating account state under it or entering at values
        # other than the setup's.
        try:
            live = self.positions(symbol)
        except RuntimeError as e:
            raise SetupError(
                "could not read positions before leverage/margin "
                "set: %s" % e)
        if live:
            raise SetupError(
                "leverage/margin change for %s refused: a position "
                "is live on the symbol and keeps its account state; "
                "entry not placed at unintended leverage/margin "
                "(NEEDS AGENT)" % symbol)
        if mode_differs(data):
            try:
                self.signer(
                    "POST",
                    "/api/v1/futures/account/change_margin_mode",
                    data={"marginMode": want_mode, "symbol": symbol,
                          "marginCoin": "USDT"})
            except RuntimeError as e:
                raise SetupError("margin mode set failed: %s; entry "
                                 "not placed" % e)
        if lev_differs(data):
            try:
                self.signer(
                    "POST", "/api/v1/futures/account/change_leverage",
                    data={"symbol": symbol, "leverage": want_lev,
                          "marginCoin": "USDT"})
            except RuntimeError as e:
                raise SetupError("leverage set failed: %s; entry "
                                 "not placed" % e)
        after = read_state()
        if lev_differs(after) or mode_differs(after):
            raise SetupError(
                "leverage/margin set did not verify for %s: wanted "
                "leverage %s margin %s, account shows leverage %s "
                "margin %s; entry not placed (NEEDS AGENT)"
                % (symbol, want_lev, want_mode,
                   after.get("leverage"), after.get("marginMode")))

    def account_id(self, ctx):
        """Bitunix has no account id (the signer uses the API key)."""
        return None


# --- IBKR --------------------------------------------------------------------

class IBKRBroker(Broker):
    """IBKR Client Portal: gateway-based (SSH to the hobby-vm gateway),
    bracket orders (parentId linkage), paper account, TP/SL via the
    bracket, ledger as the close source of truth, close fill via the close
    order's average_price. PAUSED while the ignore-ibkr flag is set: the
    monitor skips IBKR flows upstream, and this Broker refuses to place
    orders when ctx.ibkr_paused is True. It never clears the flag."""

    venue = "ibkr"

    def __init__(self, ops, instrument=None, gateway=None,
                 post_with_reply=None, sleep=None):
        super().__init__(ops, instrument)
        self.gateway = gateway or (lambda *a, **k: ops.ibkr_gateway(*a, **k))
        self.post_with_reply = post_with_reply or (
            lambda *a, **k: ops.ibkr_gateway_post_with_reply(*a, **k))
        self.sleep = sleep or (lambda s: time.sleep(s))
        self._account = None  # (account_id, is_paper), resolved once

    def _refuse_if_paused(self, ctx, what):
        if getattr(ctx, "ibkr_paused", False):
            raise BrokerPausedError("IBKR is paused (ignore-ibkr flag set); "
                                    "refusing to %s" % what)

    # --- account ---
    def _resolve_account(self, ctx=None):
        """(account_id, is_paper) from the gateway, resolved once and
        cached on the Broker and the run context. A preset
        ctx.account_id without a known paper flag does not count as
        resolved: the paper check (Batch C item 11) needs the flag
        from the venue, never an assumption."""
        if self._account is None:
            if ctx is not None \
                    and getattr(ctx, "account_id", None) is not None \
                    and getattr(ctx, "account_is_paper", None) is not None:
                self._account = (ctx.account_id, ctx.account_is_paper)
            else:
                accounts = self.gateway("GET", "/iserver/accounts")
                self._account = self.ops.ibkr_account_from_response(
                    accounts)
        if ctx is not None:
            ctx.account_id, ctx.account_is_paper = self._account
        return self._account

    def account_id(self, ctx=None):
        """The IBKR account id. Cached on ctx.account_id when a ctx is given
        (resolved once per run)."""
        return self._resolve_account(ctx)[0]

    def ensure_account(self, ctx, setup):
        """Paper-only enforcement (Batch C item 11, skill §7 invariant
        5): resolve the account and refuse, fail closed, when it is
        not a paper account. isPaper false, missing, or unreadable
        all refuse: the day IBKR unpauses against a live-account
        gateway login, no order path may proceed on the real
        account. SetupError flags NEEDS AGENT in the monitor."""
        acct_id, is_paper = self._resolve_account(ctx)
        if is_paper is not True:
            raise self.ops.SetupError(
                "IBKR account %s is not a paper account "
                "(isPaper=%r); IBKR is paper-only until proven, "
                "refusing to proceed (NEEDS AGENT)"
                % (acct_id, is_paper))

    def ledger(self, ctx):
        """The ledger dict (the close source of truth, §6)."""
        return self.gateway("GET", "/portfolio/%s/ledger" % self.account_id(ctx))

    # --- reads ---
    def order_detail(self, order_id):
        """Order status, normalized so `status` is always set (the gateway
        reports it as `order_status`)."""
        d = self.gateway("GET", "/iserver/account/order/status/%s" % order_id)
        if (isinstance(d, dict) and d.get("status") is None
                and d.get("order_status") is not None):
            d = dict(d)
            d["status"] = d["order_status"]
        return d

    def positions(self, symbol=None, ctx=None):
        """Scoped portfolio positions (Batch G item 22): this
        account's rows for `symbol`, by ticker/contractDesc, with
        signed quantity. The ledger is a venue-wide total and is
        never returned as a position: attributing it to one setup
        masked another position's P&L and filled bracket legs.
        Rows for other accounts/symbols, and rows that cannot be
        attributed to a symbol, are never claimed."""
        account = self.account_id(ctx)
        rows = self.gateway(
            "GET", "/portfolio/%s/positions/0" % account)
        if not isinstance(rows, list):
            raise RuntimeError(
                "portfolio positions returned unexpected shape: %r"
                % (type(rows).__name__,))
        out = []
        for row in rows:
            if not isinstance(row, dict):
                raise RuntimeError(
                    "portfolio positions row is not an object: %r"
                    % (row,))
            row_account = row.get("acctId", row.get("accountId"))
            if row_account is not None \
                    and str(row_account) != str(account):
                continue
            ticker = row.get("ticker") or row.get("symbol")
            if not ticker and row.get("contractDesc"):
                ticker = str(row["contractDesc"]).split()[0]
            if not ticker:
                continue
            if symbol and str(ticker).upper() != str(symbol).upper():
                continue
            pos = Position.from_ibkr_row(row, symbol=ticker)
            if pos.qty:
                out.append(pos)
        return out

    def find_position_for_entry(self, setup, qty=None):
        """IBKR fills are read from the entry order status; scoped
        position attribution happens in Position.manage against
        positions(symbol), so there is no entry match here."""
        return None

    # --- contract resolution ---
    def resolve_conid(self, ctx, symbol):
        """(conid, multiplier) for the front-month CME future,
        delegated to the instrument resolver (Batch G item 22):
        one resolver only, first month with maturity >= today,
        multiplier from contract data or refuse, never a silent
        5.0 default. Cached on the context."""
        cache = getattr(ctx, "_conid_cache", None) if ctx else None
        if cache is None and ctx is not None:
            cache = ctx._conid_cache = {}
        if cache is not None and symbol in cache:
            return cache[symbol]
        resolved = instrument_lib.resolve_front_month(
            symbol, get=lambda path: self.gateway("GET", path))
        if cache is not None:
            cache[symbol] = resolved
        return resolved

    def _account_orders(self):
        """Live account orders list, or None when unreadable."""
        try:
            d = self.gateway("GET", "/iserver/account/orders")
        except RuntimeError:
            return None
        orders = d.get("orders") if isinstance(d, dict) else None
        return orders if isinstance(orders, list) else None

    def _reread_bracket(self, conid, entry_order_type, entry_side,
                        coid=None):
        """Re-read live orders and match the bracket just placed
        (bug 3 fallback; Batch G item 22 scoping). Returns
        (entry_order_id, tp_order_id, stop_order_id) or
        (None, None, None). Attribution is scoped: a candidate
        whose cOID is ours wins; when candidates carry cOIDs and
        none is ours, another setup's bracket is never adopted;
        with no cOID information only a unique live candidate on
        this conid/type/side is adopted (never "newest wins",
        which could steal a sibling's bracket). Children match
        by parentId = the entry id."""
        orders = self._account_orders()
        if orders is None:
            return None, None, None
        want_type = "Market" if entry_order_type == "MKT" else "Limit"
        live = [o for o in orders
                if isinstance(o, dict)
                and str(o.get("conid")) == str(conid)
                and (o.get("orderType") or "") == want_type
                and (o.get("side") or "").upper() == entry_side
                and (o.get("status") or "") not in ("Inactive",
                                                    "Cancelled",
                                                    "Canceled")]
        if not live:
            return None, None, None
        entry = None
        if coid is not None:
            ours = [o for o in live
                    if o.get("cOID") == coid or o.get("cOid") == coid]
            if len(ours) == 1:
                entry = ours[0]
            elif len(ours) > 1:
                return None, None, None
            elif any(o.get("cOID") or o.get("cOid") for o in live):
                return None, None, None
        if entry is None:
            if len(live) != 1:
                return None, None, None
            entry = live[0]
        entry_id = entry.get("orderId")
        tp_id = None
        stop_id = None
        for o in orders:
            if not isinstance(o, dict) \
                    or str(o.get("parentId")) != str(entry_id):
                continue
            otype = o.get("orderType") or ""
            if otype in ("Limit", "LMT") and tp_id is None:
                tp_id = o.get("orderId")
            elif otype in ("Stop", "STP") and stop_id is None:
                stop_id = o.get("orderId")
        return (str(entry_id) if entry_id is not None else None,
                str(tp_id) if tp_id is not None else None,
                str(stop_id) if stop_id is not None else None)

    def missing_bracket_legs(self, setup):
        """Declared bracket legs with no recorded order id."""
        missing = []
        if setup.get("target") is not None \
                and not setup.get("tp_order_id"):
            missing.append("tp")
        if self.ops.stop_of(setup) is not None \
                and not setup.get("stop_order_id"):
            missing.append("stop")
        return missing

    def adopt_bracket_legs(self, ctx, setup):
        """Adopt declared TP/stop legs whose ids were never
        recorded (Batch G item 22): a unique live child order of
        this setup's entry (parentId = entry order id, or the
        deterministic setup cOID), matching leg type, closing
        side, declared price, quantity, and conid. Anything
        ambiguous or mismatched is not adopted; the caller flags
        NEEDS AGENT. Returns True when no declared leg is
        missing afterwards."""
        missing = self.missing_bracket_legs(setup)
        if not missing:
            setup.pop("bracket_legs_missing", None)
            return True
        entry_id = setup.get("order_id")
        if not entry_id:
            setup["bracket_legs_missing"] = missing
            return False
        orders = self._account_orders()
        if orders is None:
            setup["bracket_legs_missing"] = missing
            return False
        try:
            conid, _mult = self.resolve_conid(ctx, setup["symbol"])
        except Exception:
            conid = None
        direction = self.ops.direction_of(setup)
        close_side = self.ops.closing_side(direction)
        coid_re = re.compile(r"^%s-e\d+$" % re.escape(
            str(setup.get("id"))))
        declared = {"tp": (setup.get("target"), ("Limit", "LMT"),
                           "tp_order_id"),
                    "stop": (self.ops.stop_of(setup),
                             ("Stop", "STP"), "stop_order_id")}
        for leg in list(missing):
            price, types, field = declared[leg]
            candidates = []
            for o in orders:
                if not isinstance(o, dict):
                    continue
                parent = o.get("parentId")
                if str(parent) != str(entry_id) and not (
                        isinstance(parent, str)
                        and coid_re.match(parent)):
                    continue
                if (o.get("orderType") or "") not in types:
                    continue
                if (o.get("side") or "").upper() != close_side:
                    continue
                if (o.get("status") or "") in ("Inactive",
                                                "Cancelled",
                                                "Canceled"):
                    continue
                if conid is not None and o.get("conid") is not None \
                        and str(o.get("conid")) != str(conid):
                    continue
                try:
                    if float(o.get("price")) != float(price):
                        continue
                except (TypeError, ValueError):
                    continue
                qty = o.get("quantity", o.get("totalSize"))
                if qty is not None:
                    try:
                        if float(qty) != float(setup.get("size", 1)):
                            continue
                    except (TypeError, ValueError):
                        continue
                if o.get("orderId") is not None:
                    candidates.append(o)
            if len(candidates) == 1:
                setup[field] = str(candidates[0]["orderId"])
        missing = self.missing_bracket_legs(setup)
        if missing:
            setup["bracket_legs_missing"] = missing
            return False
        setup.pop("bracket_legs_missing", None)
        return True

    # --- orders ---
    def place_bracket(self, ctx, setup, entry_order_type, entry_price):
        """Bracket entry (§6): one POST of [entry, TP, stop]. Entry MKT DAY
        or LMT GTC at entry_price; TP LMT GTC and stop STP GTC as children
        (parentId = entry cOID). Returns (entry_order_id, tp_order_id,
        stop_order_id); a leg the setup does not declare (or the
        response does not carry) comes back None."""
        if entry_order_type == "LMT":
            self.ops.require_positive_limit_price(entry_price)
        self._refuse_if_paused(ctx, "place a bracket")
        ops = self.ops
        symbol = setup["symbol"]
        direction = ops.direction_of(setup)
        size = setup.get("size", 1)
        conid, _mult = self.resolve_conid(ctx, symbol)
        coid = "%s-e%d" % (setup["id"], setup.get("entry_attempts", 0) + 1)
        entry_side = "BUY" if direction == "long" else "SELL"
        close_side = ops.closing_side(direction)
        orders = []
        entry = {"conid": conid, "orderType": entry_order_type,
                 "side": entry_side,
                 "tif": "DAY" if entry_order_type == "MKT" else "GTC",
                 "quantity": size, "cOID": coid}
        if entry_order_type == "LMT":
            entry["price"] = entry_price
        orders.append(entry)
        if setup.get("target") is not None:
            orders.append({"conid": conid, "orderType": "LMT",
                           "side": close_side, "price": setup["target"],
                           "tif": "GTC", "quantity": size, "parentId": coid})
        stop = ops.stop_of(setup)
        if stop is not None:
            orders.append({"conid": conid, "orderType": "STP",
                           "side": close_side, "price": stop, "tif": "GTC",
                           "quantity": size, "parentId": coid})
        desc = ("place bracket: %s %s %s %s, TP %s, stop %s (conid %s, cOID %s)"
                % (entry_order_type, entry_side, size, symbol,
                   setup.get("target"), stop, conid, coid))
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return ("dry-run-entry", "dry-run-tp", "dry-run-stop")
        ctx.log("%s: submitting %s" % (setup.get("id"), desc))
        resp = self.post_with_reply(
            "/iserver/account/%s/orders" % self.account_id(ctx),
            {"orders": orders})
        entry_id, tp_id, stop_id = None, None, None
        if isinstance(resp, list):
            for o in resp:
                if not isinstance(o, dict):
                    continue
                oid = o.get("order_id") or o.get("orderId")
                if o.get("orderType") == entry_order_type and entry_id is None:
                    entry_id = oid
                if o.get("orderType") == "LMT" and o.get("parentId") == coid:
                    tp_id = oid
                if o.get("orderType") in ("STP", "Stop") \
                        and o.get("parentId") == coid:
                    stop_id = oid
        elif isinstance(resp, dict):
            entry_id = resp.get("order_id") or resp.get("orderId")
        # Reread not only when the entry id is missing but also
        # when a declared leg is (Batch G item 22): a bracket leg
        # the response did not carry is adopted from account
        # orders, scoped by our cOID, never orphaned silently.
        # A leg still missing afterwards returns None and the
        # placement layer records the entry and flags NEEDS
        # AGENT, so no retry places a second bracket.
        if not entry_id or (setup.get("target") is not None
                            and not tp_id) \
                or (stop is not None and not stop_id):
            r_entry, r_tp, r_stop = self._reread_bracket(
                conid, entry_order_type, entry_side, coid=coid)
            if not entry_id:
                entry_id, tp_id, stop_id = r_entry, r_tp, r_stop
            else:
                tp_id = tp_id or r_tp
                stop_id = stop_id or r_stop
        if not entry_id:
            ctx.log("%s: bracket submission returned no entry order "
                    "id: %s" % (setup.get("id"),
                                json.dumps(resp)[:300]))
            raise RuntimeError("bracket POST returned no entry order id: %s"
                               % json.dumps(resp)[:300])
        ctx.log("%s: bracket accepted by venue, entry order id %s, "
                "TP order id %s, stop order id %s"
                % (setup.get("id"), entry_id, tp_id, stop_id))
        return (str(entry_id), str(tp_id) if tp_id else None,
                str(stop_id) if stop_id else None)

    def place_market(self, ctx, setup, client_id=None):
        """Market entry: a bracket with a MKT entry. client_id is
        accepted for interface parity and ignored: IBKR placement
        ambiguity stays fail-stop (paused, paper; Batch D). Returns
        (entry_order_id, tp_order_id, stop_order_id) (the TP and stop
        are separate bracket children on IBKR)."""
        return self.place_bracket(ctx, setup, "MKT", None)

    def place_limit(self, ctx, setup, price, qty=None, client_id=None):
        """Limit entry at `price` (REQUIRED): a bracket with a LMT entry.
        client_id is accepted for interface parity and ignored
        (Batch D: IBKR ambiguity stays fail-stop).
        Returns (entry_order_id, tp_order_id, stop_order_id). `qty` is
        not supported (the line-limit replacement that sizes a re-place
        is Bitunix only); a non-None qty is refused."""
        self.ops.require_positive_limit_price(price)
        if qty is not None:
            raise self.ops.SetupError(
                "IBKR place_limit does not take an explicit qty "
                "(line-limit replacement is Bitunix only)")
        return self.place_bracket(ctx, setup, "LMT", price)

    def close_market(self, ctx, setup, position_id=None, qty=None):
        """Market close on exit: MKT on the closing side for the setup size
        (IBKR has no positionId; position_id/qty are accepted for the
        interface and unused, as before). Returns the close order id."""
        ops = self.ops
        symbol = setup["symbol"]
        direction = ops.direction_of(setup)
        size = setup.get("size", 1)
        conid, _mult = self.resolve_conid(ctx, symbol)
        coid = "%s-close" % setup["id"]
        order = {"conid": conid, "orderType": "MKT",
                 "side": ops.closing_side(direction), "tif": "DAY",
                 "quantity": size, "cOID": coid}
        desc = ("close position: market %s %s %s (conid %s)"
                % (ops.closing_side(direction), size, symbol, conid))
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return "dry-run-close"
        self._refuse_if_paused(ctx, "close a position")
        ctx.log("%s: submitting %s, cOID %s"
                % (setup.get("id"), desc, coid))
        resp = self.post_with_reply(
            "/iserver/account/%s/orders" % self.account_id(ctx),
            {"orders": [order]})
        oid = None
        if isinstance(resp, list):
            for o in resp:
                oid = o.get("order_id") or o.get("orderId") or oid
        elif isinstance(resp, dict):
            oid = resp.get("order_id") or resp.get("orderId")
        if not oid:
            ctx.log("%s: close order submission returned no order "
                    "id: %s" % (setup.get("id"),
                                json.dumps(resp)[:300]))
            raise RuntimeError("close order returned no order id: %s"
                               % json.dumps(resp)[:300])
        ctx.log("%s: close order accepted by venue, order id %s"
                % (setup.get("id"), oid))
        return str(oid)

    def cancel_order(self, ctx, setup, order_id, reason):
        """DELETE the order and verify by re-reading its status. Returns
        True on a verified cancel; None in dry-run."""
        desc = "cancel order %s (%s)" % (order_id, reason)
        if ctx.dry_run:
            ctx.would(setup["id"], desc)
            return None
        self.gateway("DELETE", "/iserver/account/%s/order/%s"
                     % (self.account_id(ctx), order_id))
        st = self.order_detail(order_id)
        if order_state(st, self.venue) != "gone":
            raise RuntimeError("cancel did not take: order %s status %s"
                               % (order_id, st.get("status")))
        return True

    def cancel_tpsl(self, ctx, setup):
        """Cancel the TP and stop bracket children before a market
        close (audit item 7). A declared leg with no recorded id
        is adopted first; still missing refuses the close
        (Batch G item 22) instead of leaving a possible orphan
        leg resting past it. Dry-run never refuses."""
        if self.missing_bracket_legs(setup) and not ctx.dry_run:
            self.adopt_bracket_legs(ctx, setup)
            missing = self.missing_bracket_legs(setup)
            if missing:
                raise self.ops.SetupError(
                    "declared bracket leg(s) %s have no recorded "
                    "order id and could not be adopted; refusing "
                    "to close under a possible orphan leg "
                    "(NEEDS AGENT)" % ", ".join(missing))
        tp_id = setup.get("tp_order_id")
        if tp_id:
            self.cancel_order(ctx, setup, tp_id, "TP cancel on exit")
        stop_id = setup.get("stop_order_id")
        if stop_id:
            self.cancel_order(ctx, setup, stop_id, "stop cancel on exit")

    def place_tpsl(self, ctx, setup, target, stop, qty):
        """Refused: moving IBKR bracket legs after entry is unproven
        live (paused, paper). The edit CLI refuses IBKR target/stop
        edits with a resting order or open position upstream; this is
        the backstop."""
        raise self.ops.SetupError(
            "IBKR TP/SL move is not built (paused, paper, unproven "
            "live); refusing to move bracket legs")

    # --- fills ---
    def read_close_fill(self, ctx, setup, close_order_id, attempts=3):
        """The close order's average_price, retried briefly (attempts=3).
        Returns (fill, None) — IBKR realized is computed from the fill.
        Raises SetupError if it never reads FILLED with a finite
        positive price (Batch H P2: a zero average_price may be a
        settling placeholder, so it retries within the attempts,
        then fails loud). Never the spot close. The error names
        the double-close hazard: the order FILLED, the position
        is likely flat, and re-firing the exit next run could
        place an opposite close; there is no persisted close
        intent on IBKR (limitation, paused/paper)."""
        last = None
        for _ in range(attempts):
            try:
                st = self.order_detail(close_order_id)
            except RuntimeError as e:
                last = str(e)
                self.sleep(1)
                continue
            if order_state(st, self.venue) == "filled":
                avg = st.get("average_price")
                if avg is not None:
                    try:
                        return self.ops.require_positive_fill(
                            avg, "IBKR close"), None
                    except self.ops.SetupError:
                        last = ("FILLED at unreadable average_price "
                                "%r" % (avg,))
                else:
                    last = "FILLED but no average_price"
            else:
                last = "status %s" % (st.get("status") or st.get("order_status"))
            self.sleep(1)
        raise self.ops.SetupError(
            "could not read the fill for close order %s (%s); "
            "the close may have FILLED and the position may be "
            "flat: do NOT re-close blindly (NEEDS AGENT)"
            % (close_order_id, last))


# --- Factory -----------------------------------------------------------------

BROKERS = {"bitunix": BitunixBroker, "ibkr": IBKRBroker}


def broker_for(setup, instrument=None, ops=None, **transport):
    """Resolve a setup dict (and optionally its Instrument) to its Broker.
    Bitunix -> BitunixBroker, IBKR -> IBKRBroker. Raises ValueError for an
    unknown venue. `ops` is the Store, lib/setup.py (helpers + SetupError);
    `transport` passes signer / gateway / post_with_reply / sleep overrides
    (the monitor's RunContext passes its VenueClient transports; tests
    pass fakes). The Instrument is held for symbol/tick context only; the
    Broker does not duplicate its symbol logic."""
    venue = setup.get("venue") if isinstance(setup, dict) else setup
    cls = BROKERS.get(venue)
    if cls is None:
        raise ValueError("no Broker for venue %r (setup %s); known venues: %s"
                         % (venue, (setup.get("id") if isinstance(setup, dict)
                                    else "?"), ", ".join(sorted(BROKERS))))
    if ops is None:
        raise ValueError("broker_for needs ops (the Store, lib/setup.py)")
    return cls(ops, instrument=instrument, **transport)
