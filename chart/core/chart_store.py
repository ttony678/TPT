"""Chart user-data store: the files under $TPT_HOME/chart/.

Tony, Dec 20 2026 (unwind): the Chart Space accumulated persistence
(drawings, chart setup copies, indicator prefs, last view, candle
cache) in its own SQLite DB. That data is user files, not Space
internals, so it lives here instead, beside the TPT setup files:

    $TPT_HOME/chart/
      drawings.json   hand-drawn rays, all symbols, ids stable
      setups.json     chart-local watching/live setup copies
      prefs.json      last view + indicator toggles
      cache.db        stale-while-error candle cache (regenerable)

No chart/data inside any repo: code and user files stay separate
(TPT ADR-0025), so `git clean -fdx` can never remove drawings.
This module lives in the TPT repo at chart/core/ (ADR-0026) and
resolves home through TPT lib/paths.py; the file layout did not
change in the move. A verbatim copy synced into a Space wrapper
(no repo around it) falls back to the same env-or-generic-default
semantics, so the wrapper must set TPT_HOME explicitly; there is
no deployment-path guard anymore.

The Space is a thin wrapper: its actions validate the boundary
shape, then call handle() here through the privileged host handler.
All business rules (status derivation, instrument sizing, delete
cascades, idempotent live-trade import/close, cache freshness and
eviction) live in this module, never duplicated in the Space.

Migration: requests may carry a `seed` snapshot of the old Space DB.
Per file, seed applies only while that file is absent, under the
store lock, preserving row ids; once a file exists the seed is
ignored and the Space DB is a read-only fallback until cutover is
verified, after which the seed plumbing comes out. The candle cache
is not seeded: it is regenerable and refills on the next fetch.

Host/VM bridge (Dec 20 2026): the Space privileged host filesystem
is NOT the VM filesystem, so host writes to $TPT_HOME/chart never
reach the real VM $TPT_HOME/chart. No silent
dual-home: this host store is the operational truth for the chart
UI until the chart is hosted from TPT itself, and the VM files are
an exported mirror, never edited independently without an explicit
import. exportFiles returns the exact drawings/setups/prefs file
contents plus sha256 hashes (cache.db excluded: regenerable,
host-local) so the agent can write and verify the mirror via
chart_sync.py; importFiles writes mirror contents back only when
the current host hashes still match the caller's base hashes (the
last synced manifest), refusing on divergence instead of
overwriting. See ADR chart-data-home.

Epic 7 (Dec 25 2026): the Space DB is the only truth; this
module derives setup values (deriveSetup) and renders export
files from a DB snapshot (renderExport, watchlist.json
included). The file ops below remain for older wrappers and
the explicit hash-guarded import; Space actions no longer
allocate ids or read chart state from files.

CLI: JSON request on stdin {op, args, seed?}, JSON response on
stdout {ok, result} or {ok: false, error}. Never places a trade.
"""

import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone

VERSION = 1
TF_SECS = {"30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800}
# Dataset cache bound (Tony Dec 20 2026, no endless bloat): one row
# per symbol+tf, capped at the 50 most recently fetched.
CACHE_MAX_ROWS = 50
# Files the host/VM bridge mirrors. cache.db stays host-local:
# regenerable candle cache, never user data worth syncing.
EXPORT_FILES = ("drawings.json", "setups.json", "prefs.json",
                "watchlist.json")
# Pre-Epic-7 exports/imports carry only these three; a missing
# watchlist.json means "leave the current list alone", never
# "clear it" (Epic 7.5 older-backup rule).
LEGACY_EXPORT_FILES = EXPORT_FILES[:3]


_paths_module = None
_paths_checked = False


def _lib_paths():
    """TPT lib/paths.py, when this file sits in the repo layout
    (chart/core/chart_store.py, repo root two levels up). A verbatim
    copy synced into a Space wrapper has no repo around it and gets
    None; resolve_home then mirrors the same semantics inline."""
    global _paths_module, _paths_checked
    if _paths_checked:
        return _paths_module
    _paths_checked = True
    repo = os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))))
    if os.path.isfile(os.path.join(repo, "lib", "paths.py")) and \
            os.path.isfile(os.path.join(repo, "chart", "core",
                                        "chart_store.py")):
        if repo not in sys.path:
            sys.path.insert(0, repo)
        try:
            from lib import paths
            _paths_module = paths
        except Exception:
            _paths_module = None
    return _paths_module


def resolve_home(env=None):
    """TPT_HOME resolution (ADR-0025/0026): env TPT_HOME wins
    (~ expands, empty counts as unset), else the generic
    ~/tpt_user_files. In the repo this delegates to lib/paths.py,
    the one resolver; a synced Space copy mirrors it. The old
    deployment-path guard is gone: a wrapper
    whose home is not the generic default sets TPT_HOME."""
    paths = _lib_paths()
    if paths is not None:
        return paths.tpt_home(env)
    environ = os.environ if env is None else env
    raw = (environ.get("TPT_HOME") or "").strip()
    return os.path.abspath(os.path.expanduser(raw or "~/tpt_user_files"))


def chart_dir(home=None):
    return os.path.join(home or resolve_home(), "chart")


def _now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _iso_to_epoch(iso):
    if not iso:
        return None
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _ms_to_iso(ms):
    if ms is None:
        return None
    return (datetime.fromtimestamp(ms / 1000, timezone.utc)
            .isoformat().replace("+00:00", "Z"))


class Store:
    """One $TPT_HOME/chart directory. Every op runs under an
    exclusive file lock so concurrent Space actions (two open
    charts, undo restore racing a drag save) serialize instead of
    clobbering each other's JSON."""

    def __init__(self, home=None):
        self.dir = chart_dir(home)
        os.makedirs(self.dir, exist_ok=True)
        self._lock_fd = os.open(os.path.join(self.dir, ".lock"),
                                os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(self._lock_fd, fcntl.LOCK_EX)

    def close(self):
        fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
        os.close(self._lock_fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- JSON files -------------------------------------------------
    def _path(self, name):
        return os.path.join(self.dir, name)

    def _read_json(self, name):
        path = self._path(name)
        if not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"{name} is corrupt: not an object")
        return data

    def _write_json(self, name, data):
        # Atomic: tmp in the same dir + rename, so a crash mid-write
        # never leaves a torn drawings file.
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=name + ".",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=False)
                f.write("\n")
            os.replace(tmp, self._path(name))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # -- seed migration (Space DB snapshot, per absent file) --------
    def apply_seed(self, seed):
        if not seed:
            return
        migrated = {}
        if self._read_json("drawings.json") is None and "drawings" in seed:
            rows = [self._seed_drawing(r) for r in seed["drawings"]]
            self._write_json("drawings.json", {
                "version": VERSION,
                "nextId": max([r["id"] for r in rows], default=0) + 1,
                "drawings": rows,
            })
            migrated["drawings"] = len(rows)
        if self._read_json("setups.json") is None and "setups" in seed:
            rows = [self._seed_setup(r) for r in seed["setups"]]
            self._write_json("setups.json", {
                "version": VERSION,
                "nextId": max([r["id"] for r in rows], default=0) + 1,
                "setups": rows,
            })
            migrated["setups"] = len(rows)
        # Marker is counts only, never a wall-clock "at": the seed
        # rides along on every op and may re-materialize prefs on
        # an ephemeral host lane, so a timestamp rewrote prefs.json
        # (and its mirror hash) on every status/export, reading as
        # a fresh change / sync conflict each time (Dec 20 2026).
        # Counts from the same DB snapshot are byte-stable.
        marker = {
            "drawings": len(seed.get("drawings") or []),
            "setups": len(seed.get("setups") or []),
        }
        prefs = self._read_json("prefs.json")
        if prefs is None and ("lastView" in seed or "indicators" in seed):
            self._write_json("prefs.json", {
                "version": VERSION,
                "lastView": seed.get("lastView"),
                "indicators": seed.get("indicators"),
                "migratedFromSpaceDb": marker,
            })
            migrated["prefs"] = True
        elif prefs is not None and "migratedFromSpaceDb" not in prefs \
                and ("drawings" in seed or "setups" in seed):
            # Prefs saved (view/toggles) before the seed ever ran:
            # complete the marker once, preserving the saved prefs,
            # instead of leaving Manage stuck on "not migrated"
            # with a Migrate retry that can never change anything.
            # A legacy marker carrying "at" is left untouched:
            # rewriting it here would churn the hash on a read op.
            prefs["migratedFromSpaceDb"] = marker
            self._write_json("prefs.json", prefs)
            migrated["prefs"] = True
        return migrated

    @staticmethod
    def _seed_drawing(r):
        return {
            "id": r["id"], "symbol": r["symbol"], "type": r["type"],
            "aTime": r["aTime"], "aPrice": r["aPrice"],
            "bTime": r.get("bTime"), "bPrice": r.get("bPrice"),
            # Epoch fallback, never now: re-seeding the same
            # snapshot must reproduce identical bytes/hashes.
            "createdAt": _ms_to_iso(r.get("createdAtMs")) or _ms_to_iso(0),
            "updatedAt": _ms_to_iso(r.get("updatedAtMs")) or _ms_to_iso(0),
        }

    @staticmethod
    def _seed_setup(r):
        out = {k: r.get(k) for k in (
            "id", "symbol", "drawingId", "direction", "trigger", "tf",
            "lineTf", "tp", "sl", "instrument", "size", "margin",
            "leverage", "category", "status", "entryPrice", "entryTime",
            "exitDrawingId", "exitPrice", "maxWait")}
        out["createdAt"] = _ms_to_iso(r.get("createdAtMs")) or _ms_to_iso(0)
        out["updatedAt"] = _ms_to_iso(r.get("updatedAtMs")) or _ms_to_iso(0)
        return out

    # -- drawings ---------------------------------------------------
    def _drawings(self):
        data = self._read_json("drawings.json")
        if data is None:
            return {"version": VERSION, "nextId": 1, "drawings": []}
        # Id allocation repair (Dec 21 2026, createDrawing kept
        # returning id 29): nextId must stay ahead of every row
        # on disk. A stale/corrupt nextId at or below max(id)
        # would hand out a duplicate id, and duplicate ids break
        # selection/undo/delete identity downstream. Repair in
        # memory; the next save persists it.
        rows = data.get("drawings") or []
        floor = max([r["id"] for r in rows], default=0) + 1
        if not isinstance(data.get("nextId"), int) \
                or data["nextId"] < floor:
            data["nextId"] = floor
        return data

    def _save_drawings(self, data):
        self._write_json("drawings.json", data)

    @staticmethod
    def _public_drawing(r):
        return {k: r[k] for k in
                ("id", "symbol", "type", "aTime", "aPrice", "bTime",
                 "bPrice")}

    def list_drawings(self, symbol):
        rows = [r for r in self._drawings()["drawings"]
                if r["symbol"] == symbol]
        rows.sort(key=lambda r: r["id"])
        return {"drawings": [self._public_drawing(r) for r in rows]}

    def create_drawing(self, args):
        if args["type"] == "t" and not args.get("b"):
            raise ValueError("Trend Ray needs two anchors.")
        data = self._drawings()
        now = _now_iso()
        row = {
            "id": data["nextId"], "symbol": args["symbol"],
            "type": args["type"],
            "aTime": args["a"]["time"], "aPrice": args["a"]["price"],
            "bTime": args["b"]["time"] if args.get("b") else None,
            "bPrice": args["b"]["price"] if args.get("b") else None,
            "createdAt": now, "updatedAt": now,
        }
        data["nextId"] += 1
        data["drawings"].append(row)
        self._save_drawings(data)
        return {"drawing": self._public_drawing(row)}

    def update_drawing(self, args):
        data = self._drawings()
        for row in data["drawings"]:
            if row["id"] == args["id"]:
                row["aTime"] = args["a"]["time"]
                row["aPrice"] = args["a"]["price"]
                row["bTime"] = args["b"]["time"] if args.get("b") else None
                row["bPrice"] = (args["b"]["price"]
                                 if args.get("b") else None)
                row["updatedAt"] = _now_iso()
                self._save_drawings(data)
                return {"drawing": self._public_drawing(row)}
        raise ValueError("That drawing no longer exists.")

    def delete_drawing(self, args):
        data = self._drawings()
        idx = next((i for i, r in enumerate(data["drawings"])
                    if r["id"] == args["id"]), None)
        if idx is None:
            return {"ok": False, "remaining": 0, "symbol": None}
        # Exactly one row: ids are unique by construction, but
        # one undo/delete must never take a duplicate-id row
        # with it (Tony Dec 21 2026, undo removed all).
        row = data["drawings"].pop(idx)
        self._save_drawings(data)
        if any(r["id"] == row["id"] for r in data["drawings"]):
            remaining = sum(1 for r in data["drawings"]
                            if r["symbol"] == row["symbol"])
            return {"ok": True, "remaining": remaining,
                    "symbol": row["symbol"]}
        # Deleting a setup line deletes its setup; deleting an exit
        # line clears that exit (core render() same rule).
        setups = self._setups()
        before = len(setups["setups"])
        setups["setups"] = [
            s for s in setups["setups"]
            if not (s["symbol"] == row["symbol"]
                    and s["drawingId"] == row["id"])]
        changed = len(setups["setups"]) != before
        for s in setups["setups"]:
            if s.get("exitDrawingId") == row["id"]:
                s["exitDrawingId"] = None
                s["updatedAt"] = _now_iso()
                changed = True
        if changed:
            self._save_setups(setups)
        remaining = sum(1 for r in data["drawings"]
                        if r["symbol"] == row["symbol"])
        return {"ok": True, "remaining": remaining, "symbol": row["symbol"]}

    def clear_drawings(self, args):
        data = self._drawings()
        removed = sum(1 for r in data["drawings"]
                      if r["symbol"] == args["symbol"])
        data["drawings"] = [r for r in data["drawings"]
                            if r["symbol"] != args["symbol"]]
        self._save_drawings(data)
        setups = self._setups()
        setups["setups"] = [s for s in setups["setups"]
                            if s["symbol"] != args["symbol"]]
        self._save_setups(setups)
        return {"removed": removed}

    # -- setups -----------------------------------------------------
    def _setups(self):
        data = self._read_json("setups.json")
        if data is None:
            return {"version": VERSION, "nextId": 1, "setups": []}
        return data

    def _save_setups(self, data):
        self._write_json("setups.json", data)

    @staticmethod
    def _public_setup(r):
        out = {k: r.get(k) for k in (
            "id", "symbol", "drawingId", "direction", "trigger", "tf",
            "lineTf", "tp", "sl", "instrument", "size", "margin",
            "leverage", "category", "status", "entryPrice", "entryTime",
            "exitDrawingId", "exitPrice", "maxWait")}
        out["createdAt"] = _iso_to_epoch(r.get("createdAt"))
        return out

    def list_setups(self, symbol):
        rows = [s for s in self._setups()["setups"]
                if s["symbol"] == symbol]
        rows.sort(key=lambda s: s["id"])
        return {"setups": [self._public_setup(s) for s in rows]}

    @staticmethod
    def _validate_setup(args):
        if args.get("exitDrawingId") is not None and \
                args["exitDrawingId"] == args.get("drawingId"):
            raise ValueError("Exit line cannot be the setup line itself.")
        # Live-trade anchoring (Dec 20 2026): a market entry is
        # already in position, and any live entry carries its exact
        # fill time so the marker anchors inside its bar (30m
        # closest) instead of a candle start. A fill time in the
        # future is a typo, never a plan.
        if args["trigger"] == "market" and not args.get("entryPrice"):
            raise ValueError("Market trigger needs an entry price: "
                             "it is already in position.")
        if args.get("entryPrice") and not args.get("entryTime"):
            raise ValueError("Live setup needs its entry time so the "
                             "fill anchors on the chart.")
        if args.get("entryTime") and \
                args["entryTime"] > time.time() + 3600:
            raise ValueError("Entry time is in the future.")
        # Instrument polymorphic: spot is quantity only, futures is
        # margin + leverage; the other sizing fields store null.
        if args["instrument"] == "spot" and not args.get("size"):
            raise ValueError("Spot setup needs a quantity above 0.")
        if args["instrument"] == "futures" and \
                (not args.get("margin") or not args.get("leverage")):
            raise ValueError("Futures setup needs margin and leverage "
                             "above 0.")

    @classmethod
    def derive_setup(cls, args):
        """Validate + derive setup-copy values, no file touched
        (Epic 7.3: the Space DB allocates the id and saves
        first; core still owns status/sizing derivation)."""
        cls._validate_setup(args)
        return {"values": cls._setup_values(args, _now_iso())}

    @staticmethod
    def _setup_values(args, now):
        return {
            "symbol": args["symbol"], "drawingId": args["drawingId"],
            "direction": args["direction"], "trigger": args["trigger"],
            "tf": args["tf"], "lineTf": args["lineTf"],
            "tp": args.get("tp"), "sl": args.get("sl"),
            "instrument": args["instrument"],
            "size": args.get("size") if args["instrument"] == "spot"
                    else None,
            "margin": args.get("margin")
                      if args["instrument"] == "futures" else None,
            "leverage": args.get("leverage")
                        if args["instrument"] == "futures" else None,
            "category": args["category"],
            # No status input: derived from entryPrice (filled =
            # live, blank = watching), never picked.
            "status": "live" if args.get("entryPrice") else "watching",
            "entryPrice": args.get("entryPrice"),
            "entryTime": args.get("entryTime")
                         if args.get("entryPrice") else None,
            "exitDrawingId": args.get("exitDrawingId"),
            "exitPrice": args.get("exitPrice"),
            "maxWait": args.get("maxWait"),
            "updatedAt": now,
        }

    def save_setup(self, args):
        self._validate_setup(args)
        data = self._setups()
        now = _now_iso()
        values = self._setup_values(args, now)
        for row in data["setups"]:
            if row["symbol"] == args["symbol"] and \
                    row["drawingId"] == args["drawingId"]:
                row.update(values)  # createdAt kept on update
                self._save_setups(data)
                return {"setup": self._public_setup(row)}
        row = {"id": data["nextId"], **values,
               # Undo restore only: recreating a deleted setup keeps
               # its original created time so expiry does not extend.
               "createdAt": (_ms_to_iso(args["createdAt"] * 1000)
                             if args.get("createdAt") else now)}
        data["nextId"] += 1
        data["setups"].append(row)
        self._save_setups(data)
        return {"setup": self._public_setup(row)}

    def delete_setup(self, args):
        data = self._setups()
        row = next((s for s in data["setups"] if s["id"] == args["id"]),
                   None)
        if row is None:
            return {"ok": False, "symbol": None}
        data["setups"] = [s for s in data["setups"]
                          if s["id"] != args["id"]]
        self._save_setups(data)
        return {"ok": True, "symbol": row["symbol"]}

    def import_live_trade(self, args):
        """Place an already-live trade as a market-entry setup:
        entry ray anchored at the 30m bar containing the exact fill
        time, exit ray reused or created from its anchors.
        Idempotent for the same fill; never places a venue trade."""
        if args["instrument"] == "spot" and not args.get("size"):
            raise ValueError("Spot setup needs a quantity above 0.")
        if args["instrument"] == "futures" and \
                (not args.get("margin") or not args.get("leverage")):
            raise ValueError("Futures setup needs margin and leverage "
                             "above 0.")
        if args["entryTime"] > time.time() + 3600:
            raise ValueError("Entry time is in the future.")
        setups = self._setups()
        same = next((s for s in setups["setups"]
                     if s["symbol"] == args["symbol"]
                     and s["status"] == "live"
                     and s.get("entryPrice") == args["entryPrice"]
                     and s.get("entryTime") == args["entryTime"]), None)
        if same is not None:
            # Same fill already on the chart: return it untouched,
            # so re-running never duplicates or rewrites edits.
            return {"setup": self._public_setup(same), "placed": False,
                    "entryDrawingId": same["drawingId"],
                    "exitDrawingId": same.get("exitDrawingId")}
        drawings = self._drawings()
        anchor_time = (args["entryTime"] // 1800) * 1800
        entry = next((d for d in drawings["drawings"]
                      if d["symbol"] == args["symbol"]
                      and d["type"] == "h"
                      and d["aTime"] == anchor_time
                      and d["aPrice"] == args["entryPrice"]), None)
        now = _now_iso()
        if entry is None:
            entry = {"id": drawings["nextId"], "symbol": args["symbol"],
                     "type": "h", "aTime": anchor_time,
                     "aPrice": args["entryPrice"], "bTime": None,
                     "bPrice": None, "createdAt": now, "updatedAt": now}
            drawings["nextId"] += 1
            drawings["drawings"].append(entry)
        exit_id = None
        if args.get("exitLine"):
            a, b = args["exitLine"]["a"], args["exitLine"]["b"]
            exit_row = next((d for d in drawings["drawings"]
                             if d["symbol"] == args["symbol"]
                             and d["type"] == "t"
                             and d["aTime"] == a["time"]
                             and d["aPrice"] == a["price"]
                             and d["bTime"] == b["time"]
                             and d["bPrice"] == b["price"]), None)
            if exit_row is None:
                exit_row = {"id": drawings["nextId"],
                            "symbol": args["symbol"], "type": "t",
                            "aTime": a["time"], "aPrice": a["price"],
                            "bTime": b["time"], "bPrice": b["price"],
                            "createdAt": now, "updatedAt": now}
                drawings["nextId"] += 1
                drawings["drawings"].append(exit_row)
            exit_id = exit_row["id"]
        self._save_drawings(drawings)
        values = {
            "symbol": args["symbol"], "drawingId": entry["id"],
            "direction": args["direction"], "trigger": "market",
            "tf": args["tf"], "lineTf": args["lineTf"],
            "tp": args.get("tp"), "sl": args.get("sl"),
            "instrument": args["instrument"],
            "size": args.get("size") if args["instrument"] == "spot"
                    else None,
            "margin": args.get("margin")
                      if args["instrument"] == "futures" else None,
            "leverage": args.get("leverage")
                        if args["instrument"] == "futures" else None,
            "category": args["category"], "status": "live",
            "entryPrice": args["entryPrice"],
            "entryTime": args["entryTime"],
            "exitDrawingId": exit_id,
            "exitPrice": None if args.get("exitLine")
                         else args.get("exitPrice"),
            "maxWait": args.get("maxWait"), "updatedAt": now,
        }
        for row in setups["setups"]:
            if row["symbol"] == args["symbol"] and \
                    row["drawingId"] == entry["id"]:
                row.update(values)
                self._save_setups(setups)
                return {"setup": self._public_setup(row), "placed": True,
                        "entryDrawingId": entry["id"],
                        "exitDrawingId": exit_id}
        row = {"id": setups["nextId"], **values, "createdAt": now}
        setups["nextId"] += 1
        setups["setups"].append(row)
        self._save_setups(setups)
        return {"setup": self._public_setup(row), "placed": True,
                "entryDrawingId": entry["id"], "exitDrawingId": exit_id}

    def close_live_trade(self, args):
        """Remove the live overlay for symbol + entry price: setup
        copy and the entry ray placed for the fill go, Tony's own
        exit drawing stays. Idempotent; never a venue trade."""
        setups = self._setups()
        live = next((s for s in setups["setups"]
                     if s["symbol"] == args["symbol"]
                     and s["status"] == "live"
                     and s.get("entryPrice") == args["entryPrice"]), None)
        if live is None:
            return {"closed": False, "setupId": None,
                    "entryDrawingId": None, "exitDrawingId": None}
        setups["setups"] = [s for s in setups["setups"]
                            if s["id"] != live["id"]]
        self._save_setups(setups)
        drawings = self._drawings()
        drawings["drawings"] = [d for d in drawings["drawings"]
                                if d["id"] != live["drawingId"]]
        self._save_drawings(drawings)
        return {"closed": True, "setupId": live["id"],
                "entryDrawingId": live["drawingId"],
                "exitDrawingId": live.get("exitDrawingId")}

    # -- prefs ------------------------------------------------------
    def _prefs(self):
        data = self._read_json("prefs.json")
        if data is None:
            return {"version": VERSION, "lastView": None,
                    "indicators": None}
        return data

    def get_last_view(self):
        view = self._prefs().get("lastView")
        if view and view.get("symbol") and view.get("tf") in TF_SECS:
            return {"symbol": view["symbol"], "tf": view["tf"]}
        return {"symbol": "ETHUSDT", "tf": "1d"}

    def save_last_view(self, args):
        prefs = self._prefs()
        view = prefs.get("lastView") or {}
        # Same view re-saved is a no-op: a fresh updatedAt would
        # churn the prefs mirror hash with no real change.
        if view.get("symbol") != args["symbol"] or \
                view.get("tf") != args["tf"]:
            prefs["lastView"] = {"symbol": args["symbol"],
                                 "tf": args["tf"],
                                 "updatedAt": _now_iso()}
            self._write_json("prefs.json", prefs)
        return {"symbol": args["symbol"], "tf": args["tf"]}

    def get_indicator_prefs(self):
        return {"toggles": self._prefs().get("indicators")}

    def save_indicator_prefs(self, args):
        prefs = self._prefs()
        if prefs.get("indicators") != args:
            prefs["indicators"] = args
            self._write_json("prefs.json", prefs)
        return {"toggles": args}

    # -- candle cache (cache.db) ------------------------------------
    def _cache_conn(self):
        conn = sqlite3.connect(self._path("cache.db"))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS chart_cache ("
            "key TEXT PRIMARY KEY, payload TEXT NOT NULL, "
            "as_of INTEGER NOT NULL)")
        return conn

    @staticmethod
    def _cached_fresh(tf, as_of_ms, data, now_ms):
        """A dataset fetched inside the current 30m sub-period
        stays correct until that sub-bar closes: computed lines
        decide on closed candles, and the live candle's high/low
        aggregate closed 30m bars plus tick sampling. A payload
        fetched earlier in the period misses sub-bar extremes
        that closed while nobody watched (Tony Dec 26 2026: LTC
        1d low 41.77 served hours after Bitunix printed 41.52),
        and the tick reconcile only exacts the latest closed
        30m bar, so crossing a 30m boundary refetches. Also
        contiguous: a boundary-race gap (synthesized live candle
        over a missing just-closed bar) must refetch, never serve.
        Weekly normal gap is 10d, a missing week 17d: 1.5 periods
        separates both."""
        secs = TF_SECS.get(tf, 86400)
        period_start = (now_ms // 1000 // secs) * secs
        sub_start = (now_ms // 1000 // 1800) * 1800
        if as_of_ms / 1000 < max(period_start, sub_start):
            return False
        if not data:
            return False

        def epoch(t):
            if isinstance(t, (int, float)):
                return t
            return datetime.fromisoformat(
                str(t).replace("Z", "+00:00")).timestamp()

        last = epoch(data[-1]["time"])
        if last != period_start:
            return False
        if len(data) > 1 and last - epoch(data[-2]["time"]) > secs * 1.5:
            return False
        return True

    def cache_get(self, args):
        if not os.path.isfile(self._path("cache.db")):
            return {"row": None}
        conn = self._cache_conn()
        try:
            cur = conn.execute(
                "SELECT payload, as_of FROM chart_cache WHERE key = ?",
                (args["key"],))
            row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            return {"row": None}
        payload, as_of_ms = row
        fresh = False
        try:
            parsed = json.loads(payload)
            fresh = self._cached_fresh(
                args["tf"], as_of_ms,
                (parsed.get("dataset") or {}).get("data") or [],
                int(time.time() * 1000))
        except Exception:
            fresh = False
        return {"row": {"payload": payload, "asOfMs": as_of_ms,
                        "fresh": fresh}}

    def cache_put(self, args):
        as_of_ms = int(time.time() * 1000)
        conn = self._cache_conn()
        try:
            conn.execute(
                "INSERT INTO chart_cache (key, payload, as_of) "
                "VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                "payload = excluded.payload, as_of = excluded.as_of",
                (args["key"], args["payload"], as_of_ms))
            conn.execute(
                "DELETE FROM chart_cache WHERE key NOT IN "
                "(SELECT key FROM chart_cache "
                "ORDER BY as_of DESC, key ASC LIMIT ?)",
                (CACHE_MAX_ROWS,))
            conn.commit()
        finally:
            conn.close()
        return {"asOfMs": as_of_ms}

    # -- host/VM bridge (export/import, hash-guarded) ---------------
    def _file_bytes(self, name):
        path = self._path(name)
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            return f.read()

    @staticmethod
    def _sha256(raw):
        return hashlib.sha256(raw).hexdigest() if raw is not None else None

    def file_hashes(self):
        return {name: self._sha256(self._file_bytes(name))
                for name in EXPORT_FILES}

    def export_files(self):
        """Exact mirror file contents + hashes for the agent to
        write into the real $TPT_HOME/chart on the VM and verify
        byte-for-byte. Absent file: content/hash null."""
        files = {}
        for name in EXPORT_FILES:
            raw = self._file_bytes(name)
            if name == "watchlist.json" and raw is None:
                # Legacy export shape: no watchlist file, no
                # entry. render_export always emits one.
                continue
            files[name] = {
                "content": raw.decode("utf-8") if raw is not None else None,
                "sha256": self._sha256(raw),
                "bytes": len(raw) if raw is not None else 0,
            }
        return {
            # Provenance, explicit: these bytes live on the Space
            # host, not yet in the VM's tpt_user_files tree.
            "store": "space-host",
            "chartDir": self.dir,
            "exportedAt": _now_iso(),
            "files": files,
            "drawings": len(self._drawings()["drawings"]),
            "setups": len(self._setups()["setups"]),
            "migratedFromSpaceDb":
                self._prefs().get("migratedFromSpaceDb"),
        }

    @staticmethod
    def render_export(snapshot):
        """Render export files from a DB snapshot (Epic 7.4:
        Space DB is truth, files are copies written when
        asked). Pure: reads/writes no file, so a stale shadow
        file can neither resurrect a deleted row nor overwrite
        another row. Snapshot rows carry ids + createdAtMs /
        updatedAtMs; ids are preserved verbatim. watchlist:
        list = persisted list, None = no row (seed applies),
        absent key = older snapshot, file omitted so a restore
        leaves the current list alone."""
        drawings = [Store._seed_drawing(r)
                    for r in snapshot.get("drawings") or []]
        setups = [Store._seed_setup(r)
                  for r in snapshot.get("setups") or []]
        payloads = {
            "drawings.json": {
                "version": VERSION,
                "nextId": max([r["id"] for r in drawings],
                              default=0) + 1,
                "drawings": drawings,
            },
            "setups.json": {
                "version": VERSION,
                "nextId": max([r["id"] for r in setups],
                              default=0) + 1,
                "setups": setups,
            },
            "prefs.json": {
                "version": VERSION,
                "lastView": snapshot.get("lastView"),
                "indicators": snapshot.get("indicators"),
                "migratedFromSpaceDb": {
                    "drawings": len(drawings),
                    "setups": len(setups),
                },
            },
        }
        if "watchlist" in snapshot:
            payloads["watchlist.json"] = {
                "version": VERSION,
                "symbols": snapshot.get("watchlist"),
            }
        files = {}
        for name, payload in payloads.items():
            raw = (json.dumps(payload, indent=2) + "\n").encode()
            files[name] = {
                "content": raw.decode("utf-8"),
                "sha256": Store._sha256(raw),
                "bytes": len(raw),
            }
        return {
            "store": "space-db",
            "chartDir": "space-db",
            "exportedAt": _now_iso(),
            "files": files,
            "drawings": len(drawings),
            "setups": len(setups),
            "watchlist": (len(snapshot["watchlist"])
                          if snapshot.get("watchlist") is not None
                          else None),
            "migratedFromSpaceDb": {
                "drawings": len(drawings), "setups": len(setups)},
        }

    @staticmethod
    def _validate_import_file(name, content):
        try:
            data = json.loads(content)
        except Exception:
            raise ValueError(f"{name} is not valid JSON; import refused.")
        if not isinstance(data, dict):
            raise ValueError(f"{name} is not a JSON object; import refused.")
        if name in ("drawings.json", "setups.json"):
            key = "drawings" if name == "drawings.json" else "setups"
            rows = data.get(key)
            if not isinstance(rows, list) or \
                    not isinstance(data.get("nextId"), int):
                raise ValueError(
                    f"{name} lacks {key} list / nextId; import refused.")
            ids = [r.get("id") for r in rows if isinstance(r, dict)]
            if len(ids) != len(rows) or \
                    any(not isinstance(i, int) for i in ids) or \
                    len(set(ids)) != len(ids):
                raise ValueError(
                    f"{name} rows need unique integer ids; import refused.")
            if ids and data["nextId"] <= max(ids):
                raise ValueError(
                    f"{name} nextId must exceed every row id; "
                    "import refused.")
        if name == "watchlist.json":
            symbols = data.get("symbols")
            if symbols is not None and (
                    not isinstance(symbols, list) or
                    any(not isinstance(x, str) for x in symbols)):
                raise ValueError(
                    "watchlist.json symbols must be a list of "
                    "strings or null; import refused.")
        return data

    def _write_bytes(self, name, raw):
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=name + ".",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.replace(tmp, self._path(name))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def import_files(self, args):
        """Write VM mirror contents back into the host store, all
        or nothing, only if every current host hash still equals
        the caller's base hash (last synced manifest). Divergence
        means the chart changed since that sync: refuse and name
        the files, never silently overwrite either home."""
        files = args.get("files") or {}
        base = args.get("baseHashes") or {}
        # watchlist.json optional (older payload): absent means
        # leave the current list/file alone, never clear it.
        names = [n for n in EXPORT_FILES if n in files]
        if set(files) not in (set(EXPORT_FILES),
                              set(LEGACY_EXPORT_FILES)) or \
                set(base) != set(files):
            raise ValueError(
                "Import needs drawings.json, setups.json, "
                "prefs.json (watchlist.json optional) contents "
                "and matching base hashes.")
        current = self.file_hashes()
        diverged = [name for name in names
                    if current[name] != base[name]]
        if diverged:
            raise ValueError(
                "Chart data changed on the Space host since the last "
                f"sync ({', '.join(diverged)}); import refused, "
                "nothing overwritten. Export and reconcile first.")
        raw = {}
        for name in names:
            content = files[name]
            if not isinstance(content, str):
                raise ValueError(f"{name} content must be text.")
            self._validate_import_file(name, content)
            raw[name] = content.encode("utf-8")
        for name in names:
            self._write_bytes(name, raw[name])
        return {"hashes": {n: self.file_hashes()[n] for n in names},
                "drawings": len(self._drawings()["drawings"]),
                "setups": len(self._setups()["setups"])}

    # -- status -----------------------------------------------------
    def status(self):
        prefs = self._prefs()
        cache_rows = 0
        if os.path.isfile(self._path("cache.db")):
            conn = self._cache_conn()
            try:
                cache_rows = conn.execute(
                    "SELECT COUNT(*) FROM chart_cache").fetchone()[0]
            finally:
                conn.close()
        return {
            "chartDir": self.dir,
            "drawings": len(self._drawings()["drawings"]),
            "setups": len(self._setups()["setups"]),
            "cacheRows": cache_rows,
            "lastView": prefs.get("lastView"),
            "indicatorsSaved": prefs.get("indicators") is not None,
            "migratedFromSpaceDb": prefs.get("migratedFromSpaceDb"),
            "files": {name: os.path.isfile(self._path(name)) for name in
                      ("drawings.json", "setups.json", "prefs.json",
                       "watchlist.json", "cache.db")},
            # Mirror fingerprints: compare against the VM sync
            # manifest to see at a glance whether the exported
            # mirror is current (host/VM bridge, Dec 20 2026).
            # Legacy shape until a watchlist file exists.
            "hashes": {n: h for n, h in self.file_hashes().items()
                       if n != "watchlist.json" or h is not None},
        }


def handle(request, home=None):
    """Dispatch one {op, args, seed?} request. Raises ValueError
    with a user-readable message on a business-rule refusal."""
    op = request.get("op")
    args = request.get("args") or {}
    with Store(home) as store:
        store.apply_seed(request.get("seed"))
        if op == "getLastView":
            return store.get_last_view()
        if op == "saveLastView":
            return store.save_last_view(args)
        if op == "getIndicatorPrefs":
            return store.get_indicator_prefs()
        if op == "saveIndicatorPrefs":
            return store.save_indicator_prefs(args)
        if op == "listDrawings":
            return store.list_drawings(args["symbol"])
        if op == "createDrawing":
            return store.create_drawing(args)
        if op == "updateDrawing":
            return store.update_drawing(args)
        if op == "deleteDrawing":
            return store.delete_drawing(args)
        if op == "clearDrawings":
            return store.clear_drawings(args)
        if op == "listSetups":
            return store.list_setups(args["symbol"])
        if op == "saveSetup":
            return store.save_setup(args)
        if op == "deleteSetup":
            return store.delete_setup(args)
        if op == "importLiveTrade":
            return store.import_live_trade(args)
        if op == "closeLiveTrade":
            return store.close_live_trade(args)
        if op == "cacheGet":
            return store.cache_get(args)
        if op == "cachePut":
            return store.cache_put(args)
        if op == "status":
            return store.status()
        if op == "deriveSetup":
            return Store.derive_setup(args)
        if op == "renderExport":
            return Store.render_export(args)
        if op == "exportFiles":
            return store.export_files()
        if op == "importFiles":
            return store.import_files(args)
        raise ValueError(f"Unknown chart store op: {op}")


def main():
    request = json.load(sys.stdin)
    try:
        result = handle(request)
    except Exception as e:  # user-readable refusal, not a crash dump
        json.dump({"ok": False, "error": str(e)}, sys.stdout)
        return
    json.dump({"ok": True, "result": result}, sys.stdout)


if __name__ == "__main__":
    main()
