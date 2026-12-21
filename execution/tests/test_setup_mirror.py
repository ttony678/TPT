#!/usr/bin/env python3
"""Tests for lib/setup_mirror.py + its trigger points (ADR-0028).

The Chart Space Manage mirror must never sit stale silently:
canonical hash over active setup files, refresh_needed vs the
recorded marker in the monitor handoff and create/edit/close
results, marker recorded only on live/successful mutation
(never dry-run), and the rows payload carrying
generated_at/source_hash/trigger for import/list to preserve.
All against throwaway temp homes; no live setup, venue, or
Space is touched.

Run: python3 execution/tests/test_setup_mirror.py
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import ROOT, load_lib, load_monitor  # noqa: E402

monitor = load_monitor()
setup_mirror = load_lib("setup_mirror")
store = load_lib("setup")
import create_setup  # noqa: E402
import edit_setup  # noqa: E402
import close as close_cli  # noqa: E402
import test_close_cli as tclose  # noqa: E402
import test_create_cli as tcc  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

NOW = dt.datetime(2026, 12, 20, 21, 31, tzinfo=dt.timezone.utc)
ROWS = os.path.join(
    ROOT, "chart", "app", "space", "scripts", "tpt_setups_rows.py")


def raw(status="watching", **over):
    setup = {"id": "x", "symbol": "BTCUSDT", "venue": "bitunix",
             "direction": "long", "status": status}
    setup.update(over)
    return json.dumps(setup).encode()


class HashTests(unittest.TestCase):
    def test_terminal_set_matches_store(self):
        self.assertEqual(setup_mirror.TERMINAL_STATUSES,
                         store.TERMINAL_STATUSES)

    def test_canonical_order_and_framing(self):
        a = [("bitunix", "a.json", raw(id="a")),
             ("ibkr", "b.json", raw(id="b", venue="ibkr"))]
        self.assertEqual(setup_mirror.source_hash_entries(a),
                         setup_mirror.source_hash_entries(a[::-1]))
        # Same bytes under another name/venue is another snapshot.
        renamed = [("bitunix", "z.json", raw(id="a")), a[1]]
        self.assertNotEqual(setup_mirror.source_hash_entries(a),
                            setup_mirror.source_hash_entries(renamed))
        # Content change changes the hash.
        changed = [("bitunix", "a.json", raw(id="a", target=1)), a[1]]
        self.assertNotEqual(setup_mirror.source_hash_entries(a),
                            setup_mirror.source_hash_entries(changed))

    def test_terminal_excluded_unreadable_included(self):
        active = [("bitunix", "a.json", raw())]
        with_terminal = active + [
            ("bitunix", "old.json", raw(status="closed_tp"))]
        self.assertEqual(
            setup_mirror.source_hash_entries(active),
            setup_mirror.source_hash_entries(with_terminal))
        unreadable = active + [("bitunix", "bad.json", None)]
        empty = active + [("bitunix", "bad.json", b"")]
        self.assertNotEqual(
            setup_mirror.source_hash_entries(active),
            setup_mirror.source_hash_entries(unreadable))
        self.assertNotEqual(
            setup_mirror.source_hash_entries(unreadable),
            setup_mirror.source_hash_entries(empty))
        # Non-object / unparseable JSON still counts (unreadable).
        junk = active + [("bitunix", "bad.json", b"not json")]
        self.assertNotEqual(
            setup_mirror.source_hash_entries(active),
            setup_mirror.source_hash_entries(junk))

    def test_empty_home_hash_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                setup_mirror.source_hash(
                    setups_root=os.path.join(tmp, "setups")),
                setup_mirror.source_hash_entries([]))


class MarkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "setups")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(os.path.join(self.root, "bitunix"))
        os.makedirs(self.state)
        self.path = os.path.join(self.root, "bitunix", "a.json")
        with open(self.path, "wb") as f:
            f.write(raw())

    def tearDown(self):
        self.tmp.cleanup()

    def info(self, **kw):
        kw.setdefault("now", NOW)
        return setup_mirror.refresh_info(
            "monitor", setups_root=self.root, state_dir=self.state,
            **kw)

    def test_announce_once_then_quiet_then_change(self):
        first = self.info(write_marker=True)
        self.assertTrue(first["refresh_needed"])
        self.assertTrue(first["marker_updated"])
        self.assertIsNone(first["previous_source_hash"])
        second = self.info(write_marker=True)
        self.assertFalse(second["refresh_needed"])
        self.assertFalse(second["marker_updated"])
        self.assertEqual(second["previous_source_hash"],
                         first["source_hash"])
        with open(self.path, "wb") as f:
            f.write(raw(target=50000))
        third = self.info(write_marker=True)
        self.assertTrue(third["refresh_needed"])
        self.assertNotEqual(third["source_hash"],
                            first["source_hash"])

    def test_no_write_without_write_marker(self):
        info = self.info()
        self.assertTrue(info["refresh_needed"])
        self.assertFalse(info["marker_updated"])
        self.assertFalse(os.path.exists(
            setup_mirror.marker_path(self.state)))

    def test_corrupt_marker_reads_as_refresh_needed(self):
        with open(setup_mirror.marker_path(self.state), "w") as f:
            f.write("{corrupt")
        info = self.info(write_marker=True)
        self.assertTrue(info["refresh_needed"])
        self.assertTrue(info["marker_updated"])
        self.assertFalse(self.info()["refresh_needed"])

    def test_root_derivation_never_falls_back_to_live(self):
        self.assertEqual(
            setup_mirror.setups_root_for(path=self.path),
            self.root)
        completed = os.path.join(
            self.root, "bitunix", "completed", "a.json")
        self.assertEqual(
            setup_mirror.setups_root_for(path=completed),
            self.root)
        self.assertEqual(
            setup_mirror.setups_root_for(state_dir=self.state),
            self.root)
        self.assertIsNone(setup_mirror.setups_root_for(
            path=os.path.join(self.tmp.name, "stray.json"),
            state_dir=os.path.join(self.tmp.name, "elsewhere")))


class RowsScriptTests(unittest.TestCase):
    def test_payload_metadata_hash_matches_lib(self):
        with tempfile.TemporaryDirectory() as home:
            venue_dir = os.path.join(home, "setups", "bitunix")
            os.makedirs(venue_dir)
            setup = ter.limit_setup()
            with open(os.path.join(venue_dir, setup["id"] + ".json"),
                      "w") as f:
                json.dump(setup, f, indent=2)
            with open(os.path.join(venue_dir, "old.json"), "w") as f:
                json.dump({"id": "old", "status": "closed_tp",
                           "symbol": "ETHUSDT"}, f)
            env = dict(os.environ, TPT_DIR=ROOT, TPT_HOME=home)
            proc = subprocess.run(
                [sys.executable, ROWS, "--trigger", "monitor"],
                capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["trigger"], "monitor")
            self.assertEqual(len(payload["setups"]), 1)
            self.assertEqual(payload["unreadable"], 0)
            # Automatic overlay geometry rides the same payload:
            # entry/TP/exit numeric, no size/P&L fields.
            overlay = payload["setups"][0]["overlay"]
            self.assertEqual(overlay["state"], "watching")
            self.assertEqual(overlay["entryKind"], "limit")
            self.assertEqual(overlay["entryPrice"], 47000.0)
            self.assertEqual(overlay["tp"], 50000)
            self.assertEqual(overlay["exitPrice"], 46000)
            self.assertNotIn("size", overlay)
            self.assertTrue(payload["generated_at"])
            self.assertEqual(
                payload["source_hash"],
                setup_mirror.source_hash(
                    setups_root=os.path.join(home, "setups")))

    def test_bad_trigger_arg_refuses(self):
        proc = subprocess.run(
            [sys.executable, ROWS, "--nope"],
            capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)


class MonitorHandoffTests(unittest.TestCase):
    def run_monitor(self, tmp, dry_run=False):
        setup_dir = os.path.join(tmp, "setups")
        out_dir = os.path.join(tmp, "state")
        for venue in ("bitunix", "ibkr"):
            os.makedirs(os.path.join(setup_dir, venue), exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)
        flag = os.path.join(tmp, "ignore-ibkr")
        with open(flag, "w") as f:
            f.write("")
        return monitor.run(
            NOW, dry_run=dry_run, setup_dir=setup_dir,
            out_dir=out_dir, force_down="bitunix",
            ignore_ibkr_file=flag,
            bitunix_defaults_file=os.path.join(tmp, "no-defaults"),
            checker_mock={}, venue_mock={})

    def test_handoff_announces_once_and_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self.run_monitor(tmp)
            mirror = first["setup_mirror"]
            self.assertEqual(mirror["trigger"], "monitor")
            self.assertTrue(mirror["refresh_needed"])
            self.assertTrue(mirror["marker_updated"])
            self.assertEqual(
                mirror["source_hash"],
                setup_mirror.source_hash_entries([]))
            second = self.run_monitor(tmp)
            self.assertFalse(second["setup_mirror"]["refresh_needed"])
            # The queued handoff carries the same verdict.
            queue = os.path.join(tmp, "state", "handoffs")
            queued = []
            for name in sorted(os.listdir(queue)):
                with open(os.path.join(queue, name)) as f:
                    queued.append(json.load(f))
            self.assertTrue(all("setup_mirror" in q for q in queued))

    def test_dry_run_announces_but_never_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            handoff = self.run_monitor(tmp, dry_run=True)
            self.assertTrue(handoff["setup_mirror"]["refresh_needed"])
            self.assertFalse(handoff["setup_mirror"]["marker_updated"])
            self.assertFalse(os.path.exists(os.path.join(
                tmp, "state", setup_mirror.MARKER_FILENAME)))


class CliTriggerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, "state"))
        os.makedirs(os.path.join(self.home, "config"))
        with open(os.path.join(self.home, "config",
                               "bitunix-defaults.json"), "w") as f:
            json.dump({"leverage": 5, "margin_mode": "CROSS"}, f)
        self.marker = os.path.join(
            self.home, "state", setup_mirror.MARKER_FILENAME)

    def tearDown(self):
        self.tmp.cleanup()

    def create_market(self):
        code, out = create_setup.create_setup(
            tcc.intent("market"), now=NOW, tpt_home=self.home,
            dry_run=True, place=False, lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        self.assertTrue(out["setup_mirror"]["refresh_needed"])
        self.assertFalse(out["setup_mirror"]["marker_updated"])
        self.assertFalse(os.path.exists(self.marker))

        code, out = create_setup.create_setup(
            tcc.intent("market"), now=NOW, tpt_home=self.home,
            place=False, lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        mirror = out["setup_mirror"]
        self.assertEqual(mirror["trigger"], "create")
        self.assertTrue(mirror["refresh_needed"])
        self.assertTrue(mirror["marker_updated"])
        self.assertEqual(
            mirror["source_hash"],
            setup_mirror.source_hash(
                setups_root=os.path.join(self.home, "setups")))
        with open(self.marker) as f:
            self.assertEqual(json.load(f)["source_hash"],
                             mirror["source_hash"])
        return out["path"]

    def test_create_marks_and_dry_run_does_not(self):
        self.create_market()

    def test_edit_marks_on_save_only(self):
        path = self.create_market()
        # Dry-run edit: verdict present, marker untouched.
        with open(self.marker, "rb") as f:
            before = f.read()
        code, out = edit_setup.edit_setup(
            path, [("note", "dry")], [], now=NOW, dry_run=True,
            lock_dir=os.path.join(self.home, "state"),
            lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        self.assertFalse(out["setup_mirror"]["marker_updated"])
        with open(self.marker, "rb") as f:
            self.assertEqual(f.read(), before)
        # Real edit: hash changes, refresh announced + marked.
        code, out = edit_setup.edit_setup(
            path, [("note", "real")], [], now=NOW,
            lock_dir=os.path.join(self.home, "state"),
            lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["setup_mirror"]["trigger"], "edit")
        self.assertTrue(out["setup_mirror"]["refresh_needed"])
        self.assertTrue(out["setup_mirror"]["marker_updated"])
        # Refused edit: no save, no marker churn.
        with open(self.marker, "rb") as f:
            before = f.read()
        code, out = edit_setup.edit_setup(
            path, [("status", "in_trade")], [], now=NOW,
            lock_dir=os.path.join(self.home, "state"),
            lock_timeout=0.2)
        self.assertEqual(code, 1, out)
        self.assertFalse(out["setup_mirror"]["refresh_needed"])
        self.assertFalse(out["setup_mirror"]["marker_updated"])
        with open(self.marker, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_close_marks_and_queues_mirror_verdict(self):
        venue_dir = os.path.join(self.home, "setups", "bitunix")
        os.makedirs(venue_dir)
        setup = tclose.live_setup()
        path = os.path.join(venue_dir, setup["id"] + ".json")
        with open(path, "w") as f:
            json.dump(setup, f, indent=2)
        broker = tclose.CloseBroker()
        # Dry-run close: verdict present, nothing marked.
        code, out = close_cli.close(
            path, now=NOW, dry_run=True,
            brokers={"bitunix": broker},
            lock_dir=os.path.join(self.home, "state"),
            lock_timeout=0.2)
        self.assertEqual((code, out["result"]), (0, "would_close"),
                         out)
        self.assertFalse(out["setup_mirror"]["marker_updated"])
        self.assertFalse(os.path.exists(self.marker))
        # Real close: archived out of the active set, announced
        # and marked; the queued handoff carries the verdict.
        code, out = close_cli.close(
            path, reason="take the win", now=NOW,
            brokers={"bitunix": broker},
            lock_dir=os.path.join(self.home, "state"),
            lock_timeout=0.2)
        self.assertEqual((code, out["result"]), (0, "closed"), out)
        mirror = out["setup_mirror"]
        self.assertEqual(mirror["trigger"], "close")
        self.assertTrue(mirror["refresh_needed"])
        self.assertTrue(mirror["marker_updated"])
        self.assertEqual(
            mirror["source_hash"],
            setup_mirror.source_hash_entries([]))
        with open(out["handoff_queued"]) as f:
            queued = json.load(f)
        self.assertEqual(queued["setup_mirror"]["source_hash"],
                         mirror["source_hash"])
        self.assertTrue(queued["setup_mirror"]["refresh_needed"])


if __name__ == "__main__":
    unittest.main()
