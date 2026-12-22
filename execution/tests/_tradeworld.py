#!/usr/bin/env python3
"""A fake Bitunix and the world around it (ADR-0035).

Only the edges are fake: the process call, HTTP, the clock, and
sleep. Everything between them is the production code: the signer,
the transport, the Broker, the checker, Placement, Position, the
monitor, place.py and close.py, the report, and the files.

  subprocess.run -> TradeWorld._run
      ssh ... "bitunix.py ..."     -> the signer's real main()
      python3 .../check_setup.py   -> the checker's real main()
      anything else                -> AssertionError (no network, ever)
  signer opener.open -> FakeBitunix.private  (checks the signature)
  urlopen            -> FakeBitunix.public   (klines, price, precision)

FakeBitunix keeps ONE state, so two reads can never contradict each
other unless a test asks for lag. How sure we are of each behavior:

  live-verified  resting-order rows under data.orderList with a string
                 total; clientId echoed; no clientId deduplication;
                 position and history row keys the code reads; position
                 ctime within 260ms of its order's mtime; realizedPNL
                 net of fees (all Dec 13, 2026, ADR-0016)
  documented     codes 20007, 10006 and 30004, and every error sent as
                 HTTP 200 with a code (Bitunix error page, Dec 22,
                 2026; not seen live)
  assumed        a market order that fills only in part ends CANCELED
                 with tradeQty; reads can lag a write; a position's
                 TP/SL rows go when the position goes; a history row
                 has side, ctime and maxQty; a market close that
                 fills short ends CANCELED with tradeQty, and whether
                 history then lists the position is a test's choice;
                 how much of a partly filled order its TP/SL covers
                 (tpsl_covers_order); any other error code

Every order the setup under test sends is checked as it arrives: the
quantity it could end up holding may never exceed the setup size.
"""
import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import traceback
import threading
import types
import unittest
import unittest.mock as mock
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import EXECUTION_DIR, ROOT, load_checker, load_monitor  # noqa: E402

monitor = load_monitor()
import health  # noqa: E402
import instrument  # noqa: E402
import setup as store  # noqa: E402
import venue as venue_api  # noqa: E402

UTC = dt.timezone.utc
REAL_DATETIME = dt.datetime
REAL_RUN = subprocess.run
API_KEY, SECRET = "test-key", "test-secret"
HALF_HOUR = dt.timedelta(minutes=30)
LOST = "lost"          # the venue acted (or not); its reply never arrives
START = REAL_DATETIME(2026, 12, 15, 12, 1, tzinfo=UTC)
ORDER_NOT_FOUND = 20007


def load_script(name, *parts):
    """A production script as a module, under a name of its own."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(ROOT, *parts))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


signer_script = load_script("tw_bitunix_signer", "bitunix", "bitunix.py")
place_script = load_script("tw_place_cli", "execution", "place.py")
close_script = load_script("tw_close_cli", "execution", "close.py")
edit_script = load_script("tw_edit_cli", "execution", "edit_setup.py")


def num(value):
    """A quantity or price as the venue writes it."""
    return repr(round(float(value), 9))


def ms(when):
    return str(int(when.timestamp() * 1000))


class CodedError(Exception):
    """The venue's own error: a code and a message, HTTP 200 unless
    `http` says otherwise."""

    def __init__(self, code, msg="error", http=200):
        super().__init__(msg)
        self.code, self.msg, self.http = code, msg, http


class Died(BaseException):
    """The run was killed: nothing below may catch this and carry on."""


class FakeBitunix:
    """One account on one exchange. Tests set the public attributes;
    the code under test only ever reaches private() and public()."""

    def __init__(self, clock, price=47000.0):
        self.clock = clock
        self.price = price
        self.bars = {}               # 30m open -> (open, high, low, close)
        self.hidden_bars = set()     # (interval, open) not yet published
        self.feed_down = self.anchor_feed_down = False
        self.precision = 1
        self.leverage, self.margin_mode = 5, "CROSS"
        self.orders, self.positions = [], []
        self.tpsl, self.history = [], []
        self.fill_fraction = 1.0     # of the next market order
        # Of the next market close; below 1 it fills short and the
        # rest stays open. With history_on_partial_close a history
        # row appears for the position anyway (assumed worst case;
        # unknown live, brief workflow 3).
        self.close_fraction = 1.0
        self.history_on_partial_close = False
        # A fill's TP/SL covers what the position holds, or (True) the
        # whole order however little of it filled.
        self.tpsl_covers_order = False
        # Minutes a write stays invisible to each read.
        self.order_lag = self.position_lag = self.history_lag = 0
        self.faults = []
        self.calls = []              # (method, path, params, body)
        self.problems = []           # broken rules; the world asserts none
        self.die_at = None           # (nth POST, "before" | "after")
        self.posts = 0
        self.size_limit = None
        self._ids = 1000

    # --- faults ---
    def fault(self, path, reply=None, when="before", times=1, do=None,
              http=200):
        """Arm the next `times` calls ending in `path`. `reply` is a
        venue code or LOST; "before" means the venue never acted,
        "after" that it did. `do` runs at that moment instead (or as
        well), to change the world between two calls."""
        self.faults.append(dict(path=path, reply=reply, when=when,
                                left=times, do=do, http=http))

    def _apply_faults(self, path, when):
        for f in list(self.faults):
            if f["when"] != when or not path.endswith(f["path"]):
                continue
            f["left"] -= 1
            if f["left"] <= 0:
                self.faults.remove(f)
            if f["do"]:
                f["do"]()
            if f["reply"] == LOST:
                raise TimeoutError("timed out")
            if f["reply"] is not None:
                raise CodedError(f["reply"], "injected", f["http"])

    # --- HTTP edges ---
    def problem(self, text):
        self.problems.append(text)
        raise AssertionError(text)

    def private(self, request):
        """One signed request, as the exchange would check it."""
        url = urllib.parse.urlsplit(request.full_url)
        if url.netloc != "fapi.bitunix.com":
            self.problem("signed request to %s" % url.netloc)
        params = dict(p.split("=", 1) for p in url.query.split("&") if p)
        body = (request.data or b"").decode("utf-8")
        head = {k.lower(): v for k, v in request.header_items()}
        digest = hashlib.sha256((
            head["nonce"] + head["timestamp"] + API_KEY
            + "".join(k + params[k] for k in sorted(params))
            + body).encode()).hexdigest()
        if head["api-key"] != API_KEY or head["sign"] != hashlib.sha256(
                (digest + SECRET).encode()).hexdigest():
            self.problem("bad signature for %s" % request.full_url)
        if abs(int(head["timestamp"]) - int(ms(self.clock()))) > 60000:
            self.problem("request signed at the wrong time")
        method, data = request.get_method(), json.loads(body or "null")
        self.calls.append((method, url.path, params, data))
        name = "%s %s" % (method, url.path.replace("/api/v1/futures/", ""))
        handler = self.ENDPOINTS.get(name)
        if handler is None:
            self.problem("unknown endpoint: %s" % name)
        self.posts += method == "POST"
        doomed = self.die_at if method == "POST" else None
        if doomed == (self.posts, "before"):
            raise Died()
        try:
            self._apply_faults(url.path, "before")
            out = handler(self, params if method == "GET" else data)
            if doomed == (self.posts, "after"):
                raise Died()
            self._apply_faults(url.path, "after")
            reply, http = {"code": 0, "msg": "Success", "data": out}, 200
        except CodedError as e:
            reply, http = {"code": e.code, "msg": e.msg, "data": None}, e.http
        raw = json.dumps(reply).encode()
        if http != 200:
            raise urllib.error.HTTPError(
                request.full_url, http, "error", {}, io.BytesIO(raw))
        return raw

    def public(self, url):
        if self.feed_down:
            raise urllib.error.URLError("feed down")
        u = urllib.parse.urlsplit(url)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/api/spot/v1/market/last_price":
            return {"code": "0", "data": str(self.price)}
        if u.path == "/api/spot/v1/market/kline/history":
            if self.anchor_feed_down and "endTime" in q:
                raise urllib.error.URLError("feed down")
            rows = self._klines(q["interval"], int(q["limit"]),
                                int(q["endTime"]) if "endTime" in q
                                else None)
            return {"code": "0", "data": rows}
        if u.path == "/api/v1/futures/market/trading_pairs":
            return {"code": 0, "data": [{
                "symbol": q["symbols"], "quotePrecision": self.precision}]}
        self.problem("unknown public endpoint: %s" % url)

    def _klines(self, interval, limit, end):
        tf = next(k for k, v in instrument.INTERVALS.items()
                  if v[0] == interval)
        step = dt.timedelta(seconds=instrument.INTERVALS[tf][1])
        grid = instrument.CryptoInstrument("X", "spot")
        opened = grid.current_bar_open(self.clock(), tf) - step
        rows = []
        while len(rows) < limit:
            if (end is None or opened.timestamp() < end) \
                    and (tf, opened) not in self.hidden_bars:
                o, h, l, c = self.bar(opened, step)
                rows.append({"ts": opened.strftime("%Y-%m-%dT%H:%M:%SZ"),
                             "open": str(o), "high": str(h),
                             "low": str(l), "close": str(c)})
            opened -= step
        return rows

    def bar(self, opened, step):
        """OHLC of a bar, built from its half hours. A half hour no
        test set is flat at the last known close before it."""
        parts, at = [], opened
        while at < opened + step:
            if at in self.bars:
                parts.append(self.bars[at])
            else:
                before = [o for o in self.bars if o < at]
                flat = (self.bars[max(before)][3] if before
                        else self.base_price)
                parts.append((flat,) * 4)
            at += HALF_HOUR
        return (parts[0][0], max(p[1] for p in parts),
                min(p[2] for p in parts), parts[-1][3])

    # --- state ---
    def new_id(self):
        self._ids += 1
        return str(self._ids)

    def _visible(self, rows, lag):
        cutoff = self.clock() - dt.timedelta(minutes=lag)
        return [r for r in rows if r["_at"] <= cutoff]

    @staticmethod
    def _row(row):
        return {k: v for k, v in row.items() if not k.startswith("_")}

    def _rows(self, rows, lag):
        return [self._row(r) for r in self._visible(rows, lag)]

    def held(self, side="BUY", symbol="BTCUSDT"):
        return round(sum(float(p["qty"]) for p in self.positions
                         if p["side"] == side
                         and p["symbol"] == symbol), 9)

    def resting(self):
        return [o for o in self.orders
                if o["status"] in ("NEW_", "PART_FILLED")]

    def exposure(self):
        """What the setup's own orders hold or could still come to
        hold: filled plus resting, less closed."""
        total = 0.0
        for o in self.orders:
            if not o["clientId"]:
                continue
            done = float(o["tradeQty"])
            total += (float(o["qty"]) if o in self.resting() else done)
        return round(total - sum(h["_ours"] for h in self.history), 9)

    def open_position(self, side, qty, price=None, ours=False,
                      symbol="BTCUSDT", target=None, stop=None,
                      types=(None, None), covers=None):
        """A fill. Same symbol and side merge, as hedge mode does."""
        price = self.price if price is None else price
        pos = next((p for p in self.positions
                    if (p["symbol"], p["side"]) == (symbol, side)), None)
        if pos is None:
            pos = {"positionId": self.new_id(), "symbol": symbol,
                   "side": side, "qty": "0", "avgOpenPrice": "0",
                   "leverage": self.leverage,
                   "marginMode": self.margin_mode,
                   "ctime": ms(self.clock()), "_at": self.clock(),
                   "_ours": 0.0, "_max": 0.0, "_pnl": 0.0}
            self.positions.append(pos)
        old, new = float(pos["qty"]), float(pos["qty"]) + float(qty)
        pos["avgOpenPrice"] = num(
            (old * float(pos["avgOpenPrice"]) + float(qty) * price) / new)
        pos["qty"], pos["_max"] = num(new), max(new, pos["_max"])
        pos["_ours"] += float(qty) if ours else 0.0
        covers = num(new if covers is None else covers)
        for kind, level, stop_type in (("tp", target, types[0]),
                                       ("sl", stop, types[1])):
            if level is None:
                continue
            row = next((r for r in self.tpsl if kind + "Price" in r
                        and r["positionId"] == pos["positionId"]), None)
            if row is None:
                self.tpsl.append({
                    "id": self.new_id(), "symbol": symbol,
                    "positionId": pos["positionId"],
                    kind + "Price": str(level), kind + "Qty": covers,
                    kind + "StopType": stop_type})
            else:
                row[kind + "Qty"] = covers
        self._mark()
        return pos

    def reduce_position(self, pid, qty=None, price=None):
        """Close all or part of a position. Closed in full, its row
        moves to history and its TP/SL go with it."""
        price = self.price if price is None else price
        pos = next((p for p in self.positions
                    if p["positionId"] == str(pid)), None)
        if pos is None:
            raise CodedError(30004, "Position not exist")
        qty = float(pos["qty"]) if qty is None else float(qty)
        if qty > float(pos["qty"]) + 1e-9:
            self.problem("close of %s exceeds position %s" % (qty, pos["qty"]))
        way = 1 if pos["side"] == "BUY" else -1
        pos["_pnl"] += way * (price - float(pos["avgOpenPrice"])) * qty
        left = round(float(pos["qty"]) - qty, 9)
        pos["qty"] = num(left)
        if left > 0:
            self._mark()
            return
        self.positions.remove(pos)
        self.tpsl[:] = [r for r in self.tpsl
                        if r["positionId"] != pos["positionId"]]
        # A row a partial close left (history_on_partial_close) is
        # replaced by the final one, never listed twice.
        self.history[:] = [h for h in self.history
                           if h["positionId"] != pos["positionId"]]
        self.history.append({
            "positionId": pos["positionId"], "symbol": pos["symbol"],
            "side": pos["side"], "maxQty": num(pos["_max"]),
            "entryPrice": pos["avgOpenPrice"], "closePrice": num(price),
            "realizedPNL": num(pos["_pnl"]), "ctime": pos["ctime"],
            "mtime": ms(self.clock()), "_at": self.clock(),
            "_ours": pos["_ours"]})

    def _mark(self):
        for p in self.positions:
            way = 1 if p["side"] == "BUY" else -1
            p["unrealizedPNL"] = num(
                way * (self.price - float(p["avgOpenPrice"]))
                * float(p["qty"]))

    def fill(self, order, qty=None, price=None):
        """Fill a resting order, or the next `qty` of it."""
        left = float(order["qty"]) - float(order["tradeQty"])
        qty = left if qty is None else qty
        price = float(order["price"] or self.price) if price is None \
            else price
        order["tradeQty"] = num(float(order["tradeQty"]) + qty)
        order["status"] = ("FILLED" if qty >= left - 1e-9
                           else "PART_FILLED")
        order["avgPrice"], order["mtime"] = num(price), ms(self.clock())
        self.open_position(order["side"], qty, price,
                           ours=bool(order["clientId"]),
                           symbol=order["symbol"],
                           target=order["_tp"], stop=order["_sl"],
                           types=order["_types"],
                           covers=(order["qty"] if self.tpsl_covers_order
                                   else None))

    def move_price(self, price):
        """The last price trades through to `price`: resting limits
        it reaches fill, then TP/SL it reaches fire at their level."""
        self.price = price
        for o in self.resting():
            if o["price"] is None:
                continue
            limit = float(o["price"])
            if price <= limit if o["side"] == "BUY" else price >= limit:
                self.fill(o)
        for r in list(self.tpsl):
            pos = next((p for p in self.positions
                        if p["positionId"] == r["positionId"]), None)
            if pos is None or r not in self.tpsl:
                continue
            up = (pos["side"] == "BUY") == ("tpPrice" in r)
            level = float(r.get("tpPrice") or r.get("slPrice"))
            if price >= level if up else price <= level:
                self.reduce_position(pos["positionId"], price=level)
        self._mark()

    # --- signed endpoints ---
    def _account(self, _q):
        return {"marginCoin": "USDT", "available": "1000"}

    def _get_leverage(self, _q):
        return {"leverage": self.leverage, "marginMode": self.margin_mode}

    def _set_leverage(self, d):
        self.leverage = d["leverage"]
        return {}

    def _set_margin(self, d):
        self.margin_mode = d["marginMode"]
        return {}

    def _get_positions(self, q):
        return [r for r in self._rows(self.positions, self.position_lag)
                if q.get("symbol") in (None, r["symbol"])]

    def _get_history(self, q):
        rows = [r for r in self._rows(self.history, self.history_lag)
                if r["symbol"] == q["symbol"]]
        return {"positionList": rows, "total": str(len(rows))}

    def _get_orders(self, q):
        rows = [self._row(o) for o in self._visible(self.orders,
                                                    self.order_lag)
                if o in self.resting() and o["symbol"] == q["symbol"]
                and q.get("clientId") in (None, o["clientId"])]
        return {"orderList": rows, "total": str(len(rows))}

    def _get_order(self, q):
        field = "orderId" if "orderId" in q else "clientId"
        rows = [o for o in self._visible(self.orders, self.order_lag)
                if o[field] == q[field]]
        if not rows:
            raise CodedError(ORDER_NOT_FOUND,
                             "Order not found, please try it later")
        return self._row(rows[-1])

    def _place_order(self, d):
        if d["tradeSide"] == "CLOSE":
            order = self._record_order(dict(d, clientId=None))
            part, self.close_fraction = self.close_fraction, 1.0
            done = round(float(d["qty"]) * part, 9)
            pos = next((p for p in self.positions
                        if p["positionId"] == str(d["positionId"])), None)
            self.reduce_position(d["positionId"], done)
            order.update(status="FILLED" if part >= 1 else "CANCELED",
                         tradeQty=num(done), avgPrice=num(self.price))
            if part < 1 and self.history_on_partial_close \
                    and pos in self.positions:
                self.history.append({
                    "positionId": pos["positionId"],
                    "symbol": pos["symbol"], "side": pos["side"],
                    "maxQty": num(pos["_max"]),
                    "entryPrice": pos["avgOpenPrice"],
                    "closePrice": num(self.price),
                    "realizedPNL": num(pos["_pnl"]),
                    "ctime": pos["ctime"], "mtime": ms(self.clock()),
                    "_at": self.clock(), "_ours": 0.0})
            return {"orderId": order["orderId"]}
        if float(d["qty"]) <= 0:
            self.problem("order for quantity %s" % d["qty"])
        order = self._record_order(d)
        if self.size_limit is not None \
                and self.exposure() > self.size_limit + 1e-9:
            self.problems.append(
                "order %s takes possible exposure to %s; the setup size "
                "is %s" % (d, self.exposure(), self.size_limit))
        if d["orderType"] == "MARKET":
            part, self.fill_fraction = self.fill_fraction, 1.0
            if part > 0:
                self.fill(order, float(d["qty"]) * part, self.price)
            if part < 1:
                order["status"] = "CANCELED"
        else:
            limit = float(d["price"])
            if (self.price <= limit if d["side"] == "BUY"
                    else self.price >= limit):
                self.fill(order, price=self.price)
        return {"orderId": order["orderId"], "clientId": d.get("clientId")}

    def _record_order(self, d):
        now = ms(self.clock())
        order = {"orderId": self.new_id(), "clientId": d.get("clientId"),
                 "symbol": d["symbol"], "side": d["side"],
                 "price": d.get("price"), "qty": d["qty"],
                 "tradeQty": "0", "avgPrice": None,
                 "orderType": d["orderType"], "status": "NEW_",
                 "ctime": now, "mtime": now, "_at": self.clock(),
                 "_tp": d.get("tpPrice"), "_sl": d.get("slPrice"),
                 "_types": (d.get("tpStopType"), d.get("slStopType"))}
        self.orders.append(order)
        return order

    def _cancel_orders(self, d):
        for item in d["orderList"]:
            for o in self.resting():
                if o["orderId"] == item["orderId"]:
                    o["status"], o["mtime"] = "CANCELED", ms(self.clock())
        return {"successList": d["orderList"], "failureList": []}

    def _get_tpsl(self, q):
        return [dict(r) for r in self.tpsl if r["symbol"] == q["symbol"]]

    def _cancel_tpsl(self, d):
        before = len(self.tpsl)
        self.tpsl[:] = [r for r in self.tpsl if r["id"] != d["orderId"]]
        if len(self.tpsl) == before:
            raise CodedError(30004, "tp/sl order not exist")
        return {"orderId": d["orderId"]}

    def _place_tpsl(self, d):
        """TP/SL on an open position, as the edit CLI places it."""
        for kind in ("tp", "sl"):
            if d.get(kind + "Price") is not None:
                self.tpsl.append({
                    "id": self.new_id(), "symbol": d["symbol"],
                    "positionId": d["positionId"],
                    **{kind + k: d[kind + k]
                       for k in ("Price", "Qty", "StopType")}})
        return {"orderId": self.tpsl[-1]["id"]}

    ENDPOINTS = {
        "GET account": _account,
        "GET account/get_leverage_margin_mode": _get_leverage,
        "POST account/change_leverage": _set_leverage,
        "POST account/change_margin_mode": _set_margin,
        "GET position/get_pending_positions": _get_positions,
        "GET position/get_history_positions": _get_history,
        "GET trade/get_pending_orders": _get_orders,
        "GET trade/get_order_detail": _get_order,
        "POST trade/place_order": _place_order,
        "POST trade/cancel_orders": _cancel_orders,
        "GET tpsl/get_pending_orders": _get_tpsl,
        "POST tpsl/cancel_order": _cancel_tpsl,
        "POST tpsl/place_order": _place_tpsl,
    }


# What a real checker process loads first: the same clock and the same
# public data, served over localhost by _PublicServer.
STUB = """
import datetime as dt, os, urllib.request as r
_now = dt.datetime.fromisoformat(os.environ["TPT_TEST_NOW"])
class _D(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return _now.astimezone(tz)
dt.datetime = _D
_open = r.urlopen
def urlopen(req, timeout=None):
    url = req.full_url.split("bitunix.com", 1)[1]
    return _open(os.environ["TPT_TEST_FEED"] + url, timeout=timeout)
r.urlopen = urlopen
"""


class TradeWorld:
    """One setup's life. A context manager: the edges are patched
    inside it, and leaving it asserts the venue saw nothing wrong."""

    def __init__(self, price=47000.0, now=START, real_checker=False):
        self.now = now
        self.real_checker = real_checker
        self.venue = FakeBitunix(lambda: self.now, price)
        self.venue.base_price = price
        self.sleeps = []
        self.result = None           # the last run's handoff

    # --- edges ---
    def __enter__(self):
        self.home = tempfile.mkdtemp(prefix="tradeworld-")
        for part in ("setups/bitunix", "setups/ibkr", "state", "config"):
            os.makedirs(os.path.join(self.home, part))
        with open(os.path.join(self.home, "config", "ignore-ibkr"), "w"):
            pass
        creds = os.path.join(self.home, "credentials.json")
        with open(creds, "w", encoding="utf-8") as f:
            json.dump({"apiKey": API_KEY, "secretKey": SECRET}, f)
        world = self

        class _Clock(type):
            def __instancecheck__(cls, obj):
                return isinstance(obj, REAL_DATETIME)

        class FakeDatetime(REAL_DATETIME, metaclass=_Clock):
            @classmethod
            def now(cls, tz=None):
                return world.now.astimezone(tz)

        signer_time = types.SimpleNamespace(
            time=lambda: self.now.timestamp())
        opener = types.SimpleNamespace(
            open=lambda request, timeout=None: io.BytesIO(
                self.venue.private(request)))
        self._patches = contextlib.ExitStack()
        for patch in (
                mock.patch.dict(os.environ, {"TPT_HOME": self.home}),
                mock.patch("subprocess.run", self._run),
                mock.patch("datetime.datetime", FakeDatetime),
                mock.patch("urllib.request.urlopen", self._urlopen),
                mock.patch("urllib.request.build_opener",
                           lambda *a: opener),
                mock.patch.object(signer_script, "time", signer_time),
                mock.patch.object(signer_script, "CREDENTIALS_PATH", creds),
                mock.patch.object(venue_api, "ensure_ssh_config",
                                  lambda: None),
                mock.patch.object(health, "_retry_sleep",
                                  self.sleeps.append),
                mock.patch.dict(instrument._QUOTE_PRECISION_CACHE,
                                clear=True)):
            self._patches.enter_context(patch)
        if self.real_checker:
            self._start_server()
        return self

    def __exit__(self, kind, *exc):
        self._patches.close()
        shutil.rmtree(self.home, ignore_errors=True)
        if kind is None and self.venue.problems:
            raise AssertionError("; ".join(self.venue.problems))

    def _urlopen(self, req, timeout=None):
        return io.BytesIO(json.dumps(
            self.venue.public(req.full_url)).encode())

    def _run(self, cmd, **kw):
        if cmd[0] == "ssh":
            argv = shlex.split(cmd[-1])
            if argv[:4] == ["sudo", "-u", "apps", "/opt/bitunix/bitunix.py"]:
                return self._script(cmd, signer_script, argv[4:])
        elif cmd[0] == "python3" and cmd[1] == os.path.join(
                ROOT, "bitunix", "check_setup.py"):
            if self.real_checker:
                self.real_checks += 1
                return REAL_RUN(cmd, env=dict(
                    os.environ, PYTHONPATH=self.home, no_proxy="*",
                    TPT_TEST_NOW=self.now.isoformat(),
                    TPT_TEST_FEED=self.feed_url), **kw)
            return self._script(cmd, load_checker("bitunix"), cmd[2:])
        self.venue.problem("unexpected process: %r" % (cmd,))

    @staticmethod
    def _script(cmd, mod, argv):
        """A script's main() in this process, as a finished process."""
        out, errs, code = io.StringIO(), io.StringIO(), 0
        with mock.patch.object(sys, "argv", ["script"] + argv), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(errs):
            try:
                mod.main()
            except SystemExit as e:
                code = e.code or 0
            except Exception:
                traceback.print_exc()
                code = 1
        return subprocess.CompletedProcess(
            cmd, code, out.getvalue(), errs.getvalue())

    def _start_server(self):
        venue, self.real_checks = self.venue, 0

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(venue.public(
                    "https://x" + self.path)).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.feed_url = "http://127.0.0.1:%d" % server.server_port
        with open(os.path.join(self.home, "sitecustomize.py"), "w",
                  encoding="utf-8") as f:
            f.write(STUB)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self._patches.callback(thread.join)
        self._patches.callback(server.server_close)
        self._patches.callback(server.shutdown)

    # --- time and price ---
    def advance(self, minutes):
        self.now += dt.timedelta(minutes=minutes)

    def close_bar(self, close, low=None, high=None):
        """Trade to `close` (through low/high first) and step to one
        minute after the current half hour closes there."""
        opened = REAL_DATETIME.fromtimestamp(
            self.now.timestamp() // 1800 * 1800, UTC)
        start = self.venue.price
        path = [p for p in (low, high, close) if p is not None]
        for p in path:
            self.venue.move_price(p)
        self.venue.bars[opened] = (start, max(path + [start]),
                                   min(path + [start]), close)
        self.now = opened + HALF_HOUR + dt.timedelta(minutes=1)

    # --- the setup ---
    def write_setup(self, sid="btc-x", **fields):
        s = {"id": sid, "venue": "bitunix", "symbol": "BTCUSDT",
             "instrument_class": "crypto", "bar_source": "spot",
             "chart_feed": None, "anchor_check": "not_applicable",
             "direction": "long", "timeframe": "30m", "size": 0.02,
             "status": "watching", "category": "reps",
             "created": self.now.isoformat(), "target": 48000.0,
             "stop": 46000.0}
        s.update(fields)
        self.sid = sid
        self.venue.size_limit = s["size"]
        with open(self.path(), "w", encoding="utf-8") as f:
            json.dump(s, f)
        return s

    def path(self, archived=False):
        return os.path.join(self.home, "setups", "bitunix",
                            *(["completed"] if archived else []),
                            self.sid + ".json")

    def patch_file(self, **fields):
        """Set fields on the setup file; None removes one."""
        s = self.file()
        for key, value in fields.items():
            s.pop(key, None)
            if value is not None:
                s[key] = value
        with open(self.path(), "w", encoding="utf-8") as f:
            json.dump(s, f)
        return s

    def file(self):
        """The setup as it stands on disk, archived or not."""
        where = self.path()
        if not os.path.exists(where):
            where = self.path(archived=True)
        with open(where, encoding="utf-8") as f:
            return json.load(f)

    def archived(self):
        return os.path.exists(self.path(archived=True))

    # --- entry points ---
    def run_monitor(self, **kw):
        self.result = monitor.run(self.now, **kw)
        return self.result

    def _cli(self, script, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = script.main([self.path(), *args])
        return code, json.loads(out.getvalue())

    def place_cli(self):
        return self._cli(place_script)

    def close_cli(self, *args):
        return self._cli(close_script, *args)

    def edit_cli(self, *args):
        return self._cli(edit_script, *args)

    # --- what happened ---
    def report(self):
        return self.result["report"] or ""

    def errors(self):
        return " | ".join("%s: %s" % (e["what"], e["detail"])
                          for e in self.result["errors"])

    def log(self):
        with open(self.result["log_path"], encoding="utf-8") as f:
            return f.read()

    def sent(self):
        """Everything that changed the venue, in order, in short."""
        out = []
        for method, path, _params, d in self.venue.calls:
            if method != "POST":
                continue
            if path.endswith("trade/place_order"):
                out.append(" ".join(str(x) for x in (
                    d["tradeSide"], d["side"], d["orderType"], d["qty"],
                    d.get("price")) if x is not None))
            else:
                out.append(path.rsplit("/futures/", 1)[1])
        return out


def flat_line(price=47000.0, slope=0.0, before=START, **over):
    """A line on two half-hour bars before `before`, `slope` per bar."""
    at = REAL_DATETIME.fromtimestamp(before.timestamp() // 1800 * 1800, UTC)
    anchors = {"anchor%d" % n: {
        "price": price, "time_utc": (at - HALF_HOUR * bars).strftime(
            "%Y-%m-%d %H:%M")} for n, bars in ((1, 6), (2, 2))}
    return dict(anchors, log_slope_per_bar=slope, **over)


class WorldCase(unittest.TestCase):
    def stands(self, w, held, status, sent, report=None, side="BUY"):
        """The four things every scenario must get right: what the
        venue holds, the setup file, the orders sent, the report."""
        self.assertEqual(w.venue.held(side), held, "venue position")
        self.assertEqual(w.file()["status"], status, w.errors())
        self.assertEqual(w.sent(), sent)
        for text in [report] if isinstance(report, str) else report or []:
            self.assertIn(text, w.report())
