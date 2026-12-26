"""Chart store tests: $TPT_HOME/chart file layout, seed migration,
business rules moved out of the Space, cache freshness/eviction.

Run: python3 chart/tests/test_chart_store.py
"""

import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(
    os.path.abspath(__file__)), '..', 'core'))
import chart_store as cs


def setup_args(**over):
    args = {
        "symbol": "BTCUSDT", "drawingId": 1, "direction": "long",
        "trigger": "close", "tf": "1d", "lineTf": "1d", "tp": 50000.0,
        "sl": None, "instrument": "spot", "size": 0.5, "margin": None,
        "leverage": None, "category": "thesis", "entryPrice": None,
        "entryTime": None, "exitDrawingId": None, "exitPrice": None,
        "maxWait": None,
    }
    args.update(over)
    return args


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, op, args=None, seed=None):
        req = {"op": op, "args": args or {}}
        if seed is not None:
            req["seed"] = seed
        return cs.handle(req, home=self.home)

    def chart_file(self, name):
        with open(os.path.join(self.home, "chart", name)) as f:
            return json.load(f)

    def test_resolve_home_env_wins_and_empty_unset(self):
        self.assertEqual(
            cs.resolve_home({"TPT_HOME": "~/somewhere"}),
            os.path.join(os.path.expanduser("~"), "somewhere"))
        generic = cs.resolve_home({"TPT_HOME": "  "})
        self.assertTrue(
            generic.endswith("tpt_user_files"), generic)

    def test_drawing_crud_and_files(self):
        created = self.call("createDrawing", {
            "symbol": "ETHUSDT", "type": "t",
            "a": {"time": 1000, "price": 10.0},
            "b": {"time": 2000, "price": 12.0}})["drawing"]
        self.assertEqual(created["id"], 1)
        self.call("createDrawing", {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 1000, "price": 40000.0}, "b": None})
        listed = self.call("listDrawings", {"symbol": "ETHUSDT"})
        self.assertEqual([d["id"] for d in listed["drawings"]], [1])
        moved = self.call("updateDrawing", {
            "id": 1, "a": {"time": 1500, "price": 11.0},
            "b": {"time": 2500, "price": 13.0}})["drawing"]
        self.assertEqual(moved["aPrice"], 11.0)
        with self.assertRaises(ValueError):
            self.call("createDrawing", {
                "symbol": "ETHUSDT", "type": "t",
                "a": {"time": 1, "price": 1.0}, "b": None})
        deleted = self.call("deleteDrawing", {"id": 1})
        self.assertEqual(deleted, {"ok": True, "remaining": 0,
                                   "symbol": "ETHUSDT"})
        self.assertFalse(self.call("deleteDrawing", {"id": 99})["ok"])
        on_disk = self.chart_file("drawings.json")
        self.assertEqual(on_disk["nextId"], 3)
        self.assertEqual(len(on_disk["drawings"]), 1)

    def test_delete_drawing_removes_exactly_one_row(self):
        # Dec 21 2026 undo-removed-all hardening: even if a
        # duplicate id somehow exists on disk, one delete (one
        # undo of a create) removes one row, never both.
        for price in (10.0, 20.0):
            self.call("createDrawing", {
                "symbol": "ETHUSDT", "type": "h",
                "a": {"time": 1000, "price": price}, "b": None})
        path = os.path.join(self.home, "chart", "drawings.json")
        data = self.chart_file("drawings.json")
        data["drawings"][1]["id"] = data["drawings"][0]["id"]
        with open(path, "w") as f:
            json.dump(data, f)
        deleted = self.call("deleteDrawing", {"id": 1})
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["remaining"], 1)
        listed = self.call("listDrawings", {"symbol": "ETHUSDT"})
        self.assertEqual(len(listed["drawings"]), 1)
        self.assertEqual(listed["drawings"][0]["aPrice"], 20.0)

    def test_create_never_reuses_existing_id_stale_next_id(self):
        # Dec 21 2026: createDrawing kept returning id 29 while
        # listDrawings showed only id 28. Two guards: a stale
        # nextId at/below max(id) repairs ahead of every row,
        # so allocation never hands out a duplicate id.
        seed = {"drawings": [{
            "id": 28, "symbol": "BTCUSDT", "type": "h",
            "aTime": 1000, "aPrice": 40000.0,
            "bTime": None, "bPrice": None,
            "createdAtMs": 0, "updatedAtMs": 0}],
            "setups": [], "lastView": None, "indicators": None}
        created = self.call("createDrawing", {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 2000, "price": 41000.0}, "b": None},
            seed=seed)["drawing"]
        self.assertEqual(created["id"], 29)
        # Corrupt nextId back to 29 (shadow-file reseed shape):
        # next create must skip past the existing 29, not reuse.
        path = os.path.join(self.home, "chart", "drawings.json")
        data = self.chart_file("drawings.json")
        data["nextId"] = 29
        with open(path, "w") as f:
            json.dump(data, f)
        again = self.call("createDrawing", {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 3000, "price": 42000.0}, "b": None})["drawing"]
        self.assertEqual(again["id"], 30)
        listed = self.call("listDrawings", {"symbol": "BTCUSDT"})
        self.assertEqual([d["id"] for d in listed["drawings"]],
                         [28, 29, 30])

    def test_setup_rules_and_cascades(self):
        self.call("createDrawing", {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 1000, "price": 40000.0}, "b": None})
        self.call("createDrawing", {
            "symbol": "BTCUSDT", "type": "t",
            "a": {"time": 1000, "price": 39000.0},
            "b": {"time": 2000, "price": 38000.0}})
        saved = self.call("saveSetup", setup_args(exitDrawingId=2))["setup"]
        self.assertEqual(saved["status"], "watching")
        self.assertIsNotNone(saved["createdAt"])
        # Update keeps id + createdAt, derives live from entryPrice.
        live = self.call("saveSetup", setup_args(
            exitDrawingId=2, entryPrice=41000.0,
            entryTime=time.time() - 60))["setup"]
        self.assertEqual(live["id"], saved["id"])
        self.assertEqual(live["createdAt"], saved["createdAt"])
        self.assertEqual(live["status"], "live")
        # Refusals keep the Space-era messages.
        for bad, fragment in [
                (setup_args(exitDrawingId=1), "Exit line cannot"),
                (setup_args(trigger="market"), "Market trigger needs"),
                (setup_args(entryPrice=1.0), "entry time"),
                (setup_args(entryPrice=1.0,
                            entryTime=time.time() + 7200), "future"),
                (setup_args(size=None), "quantity"),
                (setup_args(instrument="futures", size=None,
                            margin=100.0), "margin and leverage")]:
            with self.assertRaises(ValueError) as cm:
                self.call("saveSetup", bad)
            self.assertIn(fragment, str(cm.exception))
        # Futures sizing nulls spot quantity.
        fut = self.call("saveSetup", setup_args(
            instrument="futures", margin=100.0, leverage=5.0))["setup"]
        self.assertIsNone(fut["size"])
        self.assertEqual(fut["margin"], 100.0)
        # Deleting the exit ray clears the exit, keeps the setup.
        self.call("deleteDrawing", {"id": 2})
        rows = self.call("listSetups", {"symbol": "BTCUSDT"})["setups"]
        self.assertEqual(len(rows), 1)
        # Deleting the setup line deletes its setup.
        self.call("deleteDrawing", {"id": 1})
        self.assertEqual(
            self.call("listSetups", {"symbol": "BTCUSDT"})["setups"], [])

    def test_import_and_close_live_trade_idempotent(self):
        fill_time = time.time() - 3600
        args = {
            "symbol": "BTCUSDT", "direction": "long", "tf": "1d",
            "lineTf": "1d", "tp": 47442.6, "sl": None,
            "instrument": "futures", "size": None, "margin": 100.0,
            "leverage": 10.0, "category": "thesis",
            "entryPrice": 46375.1, "entryTime": fill_time,
            "exitLine": {"a": {"time": 1000, "price": 45000.0},
                         "b": {"time": 2000, "price": 44000.0}},
            "exitPrice": None, "maxWait": None}
        placed = self.call("importLiveTrade", args)
        self.assertTrue(placed["placed"])
        again = self.call("importLiveTrade", args)
        self.assertFalse(again["placed"])
        self.assertEqual(again["setup"]["id"], placed["setup"]["id"])
        drawings = self.call(
            "listDrawings", {"symbol": "BTCUSDT"})["drawings"]
        self.assertEqual(len(drawings), 2)  # entry ray + exit ray
        entry = next(d for d in drawings
                     if d["id"] == placed["entryDrawingId"])
        self.assertEqual(entry["aTime"], (fill_time // 1800) * 1800)
        closed = self.call("closeLiveTrade", {
            "symbol": "BTCUSDT", "entryPrice": 46375.1})
        self.assertTrue(closed["closed"])
        self.assertFalse(self.call("closeLiveTrade", {
            "symbol": "BTCUSDT", "entryPrice": 46375.1})["closed"])
        # Exit drawing survives as a plain ray.
        drawings = self.call(
            "listDrawings", {"symbol": "BTCUSDT"})["drawings"]
        self.assertEqual([d["id"] for d in drawings],
                         [placed["exitDrawingId"]])

    def test_seed_migration_once_ids_preserved(self):
        seed = {
            "drawings": [{
                "id": 7, "symbol": "LTCUSDT", "type": "t",
                "aTime": 1000, "aPrice": 31.16, "bTime": 2000,
                "bPrice": 40.12, "createdAtMs": 1700000000000,
                "updatedAtMs": 1700000000000}],
            "setups": [{
                "id": 3, "symbol": "LTCUSDT", "drawingId": 7,
                "direction": "long", "trigger": "line_limit", "tf": "1d",
                "lineTf": "1d", "tp": 43.9, "sl": None,
                "instrument": "futures", "size": None, "margin": 50.0,
                "leverage": 50.0, "category": "thesis",
                "status": "watching", "entryPrice": None,
                "entryTime": None, "exitDrawingId": None,
                "exitPrice": None, "maxWait": "2 weeks",
                "createdAtMs": 1700000000000,
                "updatedAtMs": 1700000000000}],
            "lastView": {"symbol": "LTCUSDT", "tf": "1d"},
            "indicators": {"midpoints": True},
        }
        status = self.call("status", seed=seed)
        self.assertEqual(status["drawings"], 1)
        self.assertEqual(status["setups"], 1)
        self.assertEqual(status["migratedFromSpaceDb"]["drawings"], 1)
        self.assertEqual(self.call("getLastView"),
                         {"symbol": "LTCUSDT", "tf": "1d"})
        # Next ids continue past seeded ids, never collide.
        created = self.call("createDrawing", {
            "symbol": "LTCUSDT", "type": "h",
            "a": {"time": 3000, "price": 42.66}, "b": None})["drawing"]
        self.assertEqual(created["id"], 8)
        # A second seed (stale DB snapshot) never overwrites files.
        self.call("status", seed={"drawings": [], "setups": [],
                                  "lastView": None, "indicators": None})
        self.assertEqual(self.call("status")["drawings"], 2)

    def test_seed_marker_stable_no_hash_churn(self):
        # Regression (Dec 20 2026): marker carried a wall-clock
        # "at", so re-seeding on an ephemeral host lane rewrote
        # prefs.json and its mirror hash on every status/export.
        seed = {
            "drawings": [{
                "id": 7, "symbol": "LTCUSDT", "type": "h",
                "aTime": 1000, "aPrice": 42.66, "bTime": None,
                "bPrice": None, "createdAtMs": 1700000000000,
                "updatedAtMs": 1700000000000}],
            "setups": [],
            "lastView": {"symbol": "LTCUSDT", "tf": "1d"},
            "indicators": {"midpoints": True},
        }
        first = self.call("exportFiles", seed=seed)
        self.assertEqual(
            json.loads(first["files"]["prefs.json"]["content"])
            ["migratedFromSpaceDb"],
            {"drawings": 1, "setups": 0})
        # Repeated status/export with the seed riding along:
        # identical hashes, no rewrite churn.
        self.call("status", seed=seed)
        second = self.call("exportFiles", seed=seed)
        self.assertEqual(
            {n: f["sha256"] for n, f in first["files"].items()},
            {n: f["sha256"] for n, f in second["files"].items()})
        # Same seed into a fresh home (ephemeral lane re-seed)
        # reproduces byte-identical files.
        with tempfile.TemporaryDirectory() as other:
            req = {"op": "exportFiles", "args": {}, "seed": seed}
            fresh = cs.handle(req, home=other)
        self.assertEqual(
            {n: f["sha256"] for n, f in first["files"].items()},
            {n: f["sha256"] for n, f in fresh["files"].items()})
        # Prefs saved before any seed: marker completed once,
        # saved view preserved, then stable.
        with tempfile.TemporaryDirectory() as other:
            def call(op, args=None, seed=None):
                req = {"op": op, "args": args or {}}
                if seed is not None:
                    req["seed"] = seed
                return cs.handle(req, home=other)
            call("saveLastView", {"symbol": "XRPUSDT", "tf": "4h"})
            status = call("status", seed=seed)
            self.assertEqual(status["migratedFromSpaceDb"],
                             {"drawings": 1, "setups": 0})
            self.assertEqual(status["lastView"]["symbol"], "XRPUSDT")
            hashes = call("exportFiles", seed=seed)["files"]
            again = call("exportFiles", seed=seed)["files"]
            self.assertEqual(
                {n: f["sha256"] for n, f in hashes.items()},
                {n: f["sha256"] for n, f in again.items()})
        # Same-value pref saves do not churn prefs either.
        before = self.call("exportFiles")["files"]["prefs.json"]["sha256"]
        self.call("saveLastView", {"symbol": "LTCUSDT", "tf": "1d"})
        self.call("saveIndicatorPrefs", {"midpoints": True})
        after = self.call("exportFiles")["files"]["prefs.json"]["sha256"]
        self.assertEqual(before, after)

    def test_prefs_round_trip_and_defaults(self):
        self.assertEqual(self.call("getLastView"),
                         {"symbol": "ETHUSDT", "tf": "1d"})
        self.assertIsNone(self.call("getIndicatorPrefs")["toggles"])
        self.call("saveLastView", {"symbol": "XRPUSDT", "tf": "4h"})
        toggles = {"midpoints": False, "opens": True}
        self.call("saveIndicatorPrefs", toggles)
        self.assertEqual(self.call("getLastView"),
                         {"symbol": "XRPUSDT", "tf": "4h"})
        self.assertEqual(self.call("getIndicatorPrefs")["toggles"],
                         toggles)
        # Saving one pref never clobbers the other.
        self.call("saveLastView", {"symbol": "BTCUSDT", "tf": "1w"})
        self.assertEqual(self.call("getIndicatorPrefs")["toggles"],
                         toggles)

    def test_cache_freshness_and_eviction(self):
        now_ms = int(time.time() * 1000)
        period = (now_ms // 1000 // 86400) * 86400
        payload = json.dumps({"dataset": {"data": [
            {"time": period - 86400}, {"time": period}]}})
        self.call("cachePut", {"key": "BTCUSDT:1d", "payload": payload})
        row = self.call("cacheGet",
                        {"key": "BTCUSDT:1d", "tf": "1d"})["row"]
        self.assertTrue(row["fresh"])
        # Fetched earlier in the period but before the latest
        # 30m close: live high/low miss closed sub-bar extremes
        # (Tony Dec 26 2026 LTC 1d tail), so it refetches.
        data = [{"time": period - 86400}, {"time": period}]
        later = (period + 5 * 3600 + 600) * 1000
        self.assertFalse(cs.Store._cached_fresh(
            "1d", (period + 3600) * 1000, data, later))
        self.assertTrue(cs.Store._cached_fresh(
            "1d", (period + 5 * 3600 + 60) * 1000, data, later))
        # Boundary gap: missing just-closed bar is never fresh.
        gapped = json.dumps({"dataset": {"data": [
            {"time": period - 3 * 86400}, {"time": period}]}})
        self.call("cachePut", {"key": "ETHUSDT:1d", "payload": gapped})
        row = self.call("cacheGet",
                        {"key": "ETHUSDT:1d", "tf": "1d"})["row"]
        self.assertFalse(row["fresh"])
        self.assertIsNone(self.call(
            "cacheGet", {"key": "NOPE:1d", "tf": "1d"})["row"])
        for i in range(60):
            self.call("cachePut", {"key": f"S{i}:1d", "payload": payload})
        self.assertEqual(self.call("status")["cacheRows"],
                         cs.CACHE_MAX_ROWS)

    def test_export_import_bridge_hash_guarded(self):
        import hashlib
        self.call("createDrawing", {
            "symbol": "LTCUSDT", "type": "h",
            "a": {"time": 1000, "price": 42.66}, "b": None})
        self.call("saveLastView", {"symbol": "LTCUSDT", "tf": "1d"})
        export = self.call("exportFiles")
        self.assertEqual(export["store"], "space-host")
        self.assertEqual(export["drawings"], 1)
        self.assertEqual(set(export["files"]),
                         {"drawings.json", "setups.json", "prefs.json"})
        for name, entry in export["files"].items():
            if entry["content"] is None:
                self.assertIsNone(entry["sha256"], name)
            else:
                self.assertEqual(
                    entry["sha256"],
                    hashlib.sha256(
                        entry["content"].encode()).hexdigest(), name)
                self.assertEqual(entry["bytes"],
                                 len(entry["content"].encode()), name)
        status = self.call("status")
        self.assertEqual(
            status["hashes"],
            {n: e["sha256"] for n, e in export["files"].items()})
        # Import with stale base hashes refuses, writes nothing.
        files = {n: e["content"] or "{}"
                  for n, e in export["files"].items()}
        stale = {n: "0" * 64 for n in files}
        with self.assertRaises(ValueError):
            self.call("importFiles",
                      {"files": files, "baseHashes": stale})
        # Import with the exported hashes as base succeeds and
        # preserves exact bytes (hash equality mirror == host).
        base = {n: e["sha256"] for n, e in export["files"].items()}
        # setups.json may be absent pre-seed; materialize via a
        # setup save so all three files exist for the round trip.
        if files["setups.json"] == "{}":
            self.call("saveSetup", setup_args(symbol="LTCUSDT"))
            export = self.call("exportFiles")
            files = {n: e["content"]
                     for n, e in export["files"].items()}
            base = {n: e["sha256"] for n, e in export["files"].items()}
        result = self.call("importFiles",
                           {"files": files, "baseHashes": base})
        self.assertEqual(result["hashes"], base)
        # Corrupt content refused even with correct base.
        bad = dict(files, **{"drawings.json": "not json"})
        with self.assertRaises(ValueError):
            self.call("importFiles",
                      {"files": bad, "baseHashes": base})

    def test_clear_drawings_clears_setups(self):
        self.call("createDrawing", {
            "symbol": "ETHUSDT", "type": "h",
            "a": {"time": 1000, "price": 10.0}, "b": None})
        self.call("saveSetup", setup_args(symbol="ETHUSDT"))
        self.assertEqual(self.call(
            "clearDrawings", {"symbol": "ETHUSDT"})["removed"], 1)
        self.assertEqual(
            self.call("listSetups", {"symbol": "ETHUSDT"})["setups"], [])

    def test_derive_setup_no_file_and_validation(self):
        # Epic 7.3: derivation without touching files; DB saves.
        got = self.call("deriveSetup", setup_args(
            entryPrice=40000.0, entryTime=1000.0))["values"]
        self.assertEqual(got["status"], "live")
        self.assertEqual(got["size"], 0.5)
        self.assertIsNone(got["margin"])
        self.assertFalse(os.path.exists(
            os.path.join(self.home, "chart", "setups.json")))
        with self.assertRaises(ValueError):
            self.call("deriveSetup", setup_args(size=None))

    def test_render_export_from_db_snapshot_ids_preserved(self):
        # Epic 7.4/7.5: files rendered from the DB snapshot,
        # ids verbatim, watchlist included; a stale shadow
        # file on disk cannot leak a deleted row back in.
        self.call("createDrawing", {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 1000, "price": 1.0}, "b": None})
        snap = {
            "drawings": [{
                "id": 28, "symbol": "BTCUSDT", "type": "h",
                "aTime": 1000, "aPrice": 40000.0,
                "bTime": None, "bPrice": None,
                "createdAtMs": 0, "updatedAtMs": 0}],
            "setups": [], "lastView": {"symbol": "BTCUSDT",
                                       "tf": "1d"},
            "indicators": None, "watchlist": ["BTCUSDT"]}
        export = self.call("renderExport", snap)
        drawings = json.loads(
            export["files"]["drawings.json"]["content"])
        self.assertEqual([d["id"] for d in drawings["drawings"]],
                         [28])
        self.assertEqual(drawings["nextId"], 29)
        watch = json.loads(
            export["files"]["watchlist.json"]["content"])
        self.assertEqual(watch["symbols"], ["BTCUSDT"])
        self.assertEqual(export["watchlist"], 1)
        # No watchlist key (older snapshot): file omitted.
        snap2 = {k: v for k, v in snap.items() if k != "watchlist"}
        export2 = self.call("renderExport", snap2)
        self.assertNotIn("watchlist.json", export2["files"])
        # watchlist None = no DB row (seed), distinct from absent.
        export3 = self.call("renderExport",
                            dict(snap, watchlist=None))
        self.assertIsNone(json.loads(
            export3["files"]["watchlist.json"]["content"])["symbols"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
