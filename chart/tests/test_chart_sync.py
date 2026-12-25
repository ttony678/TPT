"""Chart sync tests: VM mirror apply-export 3-way check, manifest,
vm-ahead/conflict refusal, import payload round trip into the store.

Run: python3 chart/tests/test_chart_sync.py
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(
    os.path.abspath(__file__)), '..', 'core'))
import chart_store as cs
import chart_sync as sync


def export_of(home):
    return cs.handle({"op": "exportFiles", "args": {}}, home=home)


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.host = tempfile.TemporaryDirectory()
        self.vm = tempfile.TemporaryDirectory()
        cs.handle({"op": "createDrawing", "args": {
            "symbol": "LTCUSDT", "type": "h",
            "a": {"time": 1000, "price": 42.66}, "b": None}},
            home=self.host.name)
        cs.handle({"op": "saveLastView",
                   "args": {"symbol": "LTCUSDT", "tf": "1d"}},
                  home=self.host.name)
        # Materialize setups.json too (empty list file).
        cs.handle({"op": "clearDrawings",
                   "args": {"symbol": "NOPEUSDT"}}, home=self.host.name)

    def tearDown(self):
        self.host.cleanup()
        self.vm.cleanup()

    def vm_file(self, name):
        with open(os.path.join(self.vm.name, "chart", name), "rb") as f:
            return f.read()

    def test_first_sync_writes_mirror_and_manifest(self):
        export = export_of(self.host.name)
        result, code = sync.apply_export(export, self.vm.name)
        self.assertEqual((result["status"], code), ("synced", 0))
        for name, entry in export["files"].items():
            raw = self.vm_file(name)
            self.assertEqual(raw.decode(), entry["content"], name)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),
                             entry["sha256"], name)
        manifest = json.loads(self.vm_file(".sync-manifest.json"))
        self.assertEqual(manifest["hashes"], result["hashes"])
        # Second apply of the same export: up-to-date, no rewrite.
        result, code = sync.apply_export(export, self.vm.name)
        self.assertEqual((result["status"], code), ("up-to-date", 0))
        self.assertEqual(sync.check(self.vm.name)[0]["status"], "clean")

    def test_host_change_syncs_vm_change_is_vm_ahead(self):
        sync.apply_export(export_of(self.host.name), self.vm.name)
        cs.handle({"op": "createDrawing", "args": {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 2000, "price": 50000.0}, "b": None}},
            home=self.host.name)
        result, code = sync.apply_export(export_of(self.host.name),
                                         self.vm.name)
        self.assertEqual((result["status"], code), ("synced", 0))
        self.assertEqual(result["drawings"], 2)
        # Edit the mirror only: vm-ahead, host export writes nothing.
        prefs_path = os.path.join(self.vm.name, "chart", "prefs.json")
        prefs = json.loads(self.vm_file("prefs.json"))
        prefs["lastView"] = {"symbol": "ETHUSDT", "tf": "4h"}
        with open(prefs_path, "w") as f:
            json.dump(prefs, f, indent=2)
            f.write("\n")
        self.assertEqual(sync.check(self.vm.name)[0]["status"],
                         "vm-ahead")
        result, code = sync.apply_export(export_of(self.host.name),
                                         self.vm.name)
        self.assertEqual((result["status"], code), ("vm-ahead", 0))
        self.assertEqual(result["vmChanged"], ["prefs.json"])
        # Import payload carries VM contents + manifest base; the
        # store accepts it and the next export applies clean.
        payload, code = sync.import_payload(self.vm.name)
        self.assertEqual(code, 0)
        imported = cs.handle({"op": "importFiles", "args": payload},
                             home=self.host.name)
        self.assertEqual(imported["drawings"], 2)
        result, code = sync.apply_export(export_of(self.host.name),
                                         self.vm.name)
        self.assertEqual((result["status"], code), ("up-to-date", 0))
        view = cs.handle({"op": "getLastView", "args": {}},
                         home=self.host.name)
        self.assertEqual(view, {"symbol": "ETHUSDT", "tf": "4h"})

    def test_both_changed_conflict_writes_nothing(self):
        sync.apply_export(export_of(self.host.name), self.vm.name)
        before = self.vm_file("drawings.json")
        cs.handle({"op": "createDrawing", "args": {
            "symbol": "BTCUSDT", "type": "h",
            "a": {"time": 2000, "price": 50000.0}, "b": None}},
            home=self.host.name)
        prefs_path = os.path.join(self.vm.name, "chart", "prefs.json")
        with open(prefs_path, "a") as f:
            f.write(" ")
        result, code = sync.apply_export(export_of(self.host.name),
                                         self.vm.name)
        self.assertEqual((result["status"], code), ("conflict", 3))
        self.assertEqual(self.vm_file("drawings.json"), before)

    def test_no_manifest_differing_vm_files_conflict(self):
        os.makedirs(os.path.join(self.vm.name, "chart"))
        with open(os.path.join(self.vm.name, "chart",
                               "drawings.json"), "w") as f:
            f.write('{"version": 1, "nextId": 1, "drawings": []}\n')
        result, code = sync.apply_export(export_of(self.host.name),
                                         self.vm.name)
        self.assertEqual((result["status"], code), ("conflict", 3))

    def test_hash_mismatch_and_bad_shape_refused(self):
        export = export_of(self.host.name)
        export["files"]["drawings.json"]["content"] += " "
        result, code = sync.apply_export(export, self.vm.name)
        self.assertEqual((result["status"], code), ("error", 2))
        result, code = sync.apply_export({"files": {}}, self.vm.name)
        self.assertEqual((result["status"], code), ("error", 2))
        result, code = sync.import_payload(self.vm.name)
        self.assertEqual((result["status"], code), ("error", 2))

    def test_watchlist_export_syncs_and_older_export_leaves_it(self):
        # Epic 7.5: 4-file export mirrors watchlist.json; a
        # later older 3-file export leaves the VM list alone.
        sync.apply_export(export_of(self.host.name), self.vm.name)
        snap = {"drawings": [], "setups": [], "lastView": None,
                "indicators": None, "watchlist": ["BTCUSDT"]}
        export = cs.handle({"op": "renderExport", "args": snap},
                           home=self.host.name)
        result, code = sync.apply_export(export, self.vm.name)
        self.assertEqual((result["status"], code), ("synced", 0))
        kept = json.loads(self.vm_file("watchlist.json"))
        self.assertEqual(kept["symbols"], ["BTCUSDT"])
        # Older export (no watchlist entry) syncs the rest and
        # must not delete or clear the VM watchlist.
        older = export_of(self.host.name)
        self.assertNotIn("watchlist.json", older["files"])
        result, code = sync.apply_export(older, self.vm.name)
        self.assertIn(result["status"], ("synced", "up-to-date"))
        kept = json.loads(self.vm_file("watchlist.json"))
        self.assertEqual(kept["symbols"], ["BTCUSDT"])
        payload, code = sync.import_payload(self.vm.name)
        self.assertEqual(code, 0)
        self.assertIn("watchlist.json", payload["files"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
