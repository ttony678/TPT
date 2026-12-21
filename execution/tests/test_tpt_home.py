"""TPT_HOME doctor/migrate (ADR-0025): temp legacy repo + temp home.

Pins: dry-run writes nothing; migrate copies + verifies (hashes,
db integrity/row counts), preserves mtimes, never deletes the
source, never overwrites differing content (conflict aborts before
anything copies), skips locks/sidecars/examples/secrets, is
idempotent, refuses while the monitor lock is held, and doctor
reports resolved home + missing pieces with honest exit codes.
"""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import EXECUTION_DIR, load_lib, load_monitor

load_monitor()
import tpt_home  # noqa: E402  (execution/ on sys.path via monitor)
paths = load_lib("paths")
runlock = load_lib("runlock")

CLI = os.path.join(EXECUTION_DIR, "tpt_home.py")


def write(path, data, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as f:
        f.write(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class TptHomeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tpt-home-")
        self.repo = os.path.join(self.tmp.name, "repo")
        self.home = os.path.join(self.tmp.name, "home")
        data = os.path.join(self.repo, "data")
        self.active = write(
            os.path.join(data, "setups", "bitunix", "ltc-long.json"),
            '{"id": "ltc-long", "status": "watching"}\n',
            mtime=1700000000)
        write(os.path.join(data, "setups", "bitunix", "completed",
                           "old.json"), '{"id": "old"}\n')
        write(os.path.join(data, "setups", "bitunix", "img.png"),
              b"\x89PNG")
        write(os.path.join(data, "setups", "ibkr", "completed",
                           "mes.json"), '{"id": "mes"}\n')
        write(os.path.join(data, "setups", "bitunix", "examples",
                           "example-limit.json"), '{"id": "ex"}\n')
        write(os.path.join(data, "state", "last-run.json"), "{}\n")
        write(os.path.join(data, "state", "handoffs", "run-1.json"),
              "{}\n")
        write(os.path.join(data, "state", "run-2026-12-20-0001.log"),
              "log\n")
        write(os.path.join(data, "state", "bitunix-defaults.json"),
              '{"leverage": 5}\n', mtime=1690000000)
        write(os.path.join(data, "state", "ignore-ibkr"), "")
        write(os.path.join(data, "state", "monitor.lock"), "")
        write(os.path.join(data, "state", "credentials.env"),
              "SECRET=1\n")
        write(os.path.join(data, "journal", "synced.json"), "{}\n")
        write(os.path.join(data, ".journal.sync.lock"), "")
        db = os.path.join(data, "state", "outbox.db")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY)")
        conn.executemany("INSERT INTO messages VALUES (?)",
                         [(1,), (2,), (3,)])
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def doctor(self):
        return tpt_home.doctor(home=self.home, repo=self.repo)

    def migrate(self, dry_run=False):
        return tpt_home.migrate(home=self.home, repo=self.repo,
                                dry_run=dry_run)


class DoctorTests(TptHomeCase):
    def test_doctor_reports_missing_pieces_before_migrate(self):
        code, report = self.doctor()
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])
        self.assertEqual(report["tpt_home"], self.home)
        self.assertTrue(report["legacy_detected"])
        self.assertTrue(report["missing_dirs"])
        self.assertTrue(any("ltc-long" in p
                            for p in report["problems"]))
        # Doctor is read-only.
        self.assertFalse(os.path.exists(self.home))

    def test_doctor_ok_after_migrate(self):
        code, _ = self.migrate()
        self.assertEqual(code, 0)
        code, report = self.doctor()
        self.assertEqual(code, 0, report["problems"])
        self.assertTrue(report["ok"])

    def test_doctor_optional_config_absent_is_valid(self):
        os.remove(os.path.join(self.repo, "data", "state",
                               "bitunix-defaults.json"))
        os.remove(os.path.join(self.repo, "data", "state",
                               "ignore-ibkr"))
        self.assertEqual(self.migrate()[0], 0)
        code, report = self.doctor()
        self.assertEqual(code, 0, report["problems"])
        self.assertTrue(report["optional_config_missing"])


class MigrateTests(TptHomeCase):
    def test_dry_run_writes_nothing(self):
        code, report = self.migrate(dry_run=True)
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(self.home))
        statuses = {e["status"] for e in report["entries"]}
        self.assertIn("copy", statuses)

    def test_migrate_copies_verifies_and_never_deletes_source(self):
        code, report = self.migrate()
        self.assertEqual(code, 0, report["problems"])
        dest = os.path.join(self.home, "setups", "bitunix",
                            "ltc-long.json")
        self.assertEqual(sha(dest), sha(self.active))
        # mtime preserved (defaults-mtime semantics depend on it).
        self.assertEqual(int(os.stat(dest).st_mtime), 1700000000)
        defaults = os.path.join(self.home, "config",
                                "bitunix-defaults.json")
        self.assertEqual(int(os.stat(defaults).st_mtime), 1690000000)
        self.assertTrue(os.path.exists(
            os.path.join(self.home, "config", "ignore-ibkr")))
        self.assertTrue(os.path.exists(
            os.path.join(self.home, "state", "handoffs", "run-1.json")))
        self.assertTrue(os.path.exists(
            os.path.join(self.home, "journal", "synced.json")))
        for name in paths.SUBDIRS:
            self.assertTrue(os.path.isdir(
                os.path.join(self.home, name)), name)
        # Source untouched.
        self.assertTrue(os.path.exists(self.active))
        self.assertEqual(sha(self.active), sha(dest))

    def test_migrate_skips_locks_examples_and_secrets(self):
        code, report = self.migrate()
        self.assertEqual(code, 0)
        skipped = {os.path.basename(s["source"])
                   for s in report["skipped"]}
        self.assertIn("monitor.lock", skipped)
        self.assertIn(".journal.sync.lock", skipped)
        self.assertIn("credentials.env", skipped)
        self.assertIn("example-limit.json", skipped)
        for root, _dirs, files in os.walk(self.home):
            self.assertNotIn("credentials.env", files)
            self.assertNotIn("example-limit.json", files)
            # state/monitor.lock exists because migrate itself holds
            # the new lock during the copy; it is created, not copied.
            if os.path.basename(root) != "state":
                self.assertNotIn("monitor.lock", files)

    def test_migrate_database_backup_integrity_and_counts(self):
        code, _ = self.migrate()
        self.assertEqual(code, 0)
        dest = os.path.join(self.home, "state", "outbox.db")
        integrity, counts = tpt_home._db_table_counts(dest)
        self.assertEqual(integrity, "ok")
        self.assertEqual(counts, {"messages": 3})

    def test_migrate_idempotent_and_db_never_overwritten(self):
        self.assertEqual(self.migrate()[0], 0)
        # Advance the destination db; a re-run must not roll it back.
        dest = os.path.join(self.home, "state", "outbox.db")
        conn = sqlite3.connect(dest)
        conn.execute("INSERT INTO messages VALUES (4)")
        conn.commit()
        conn.close()
        code, report = self.migrate()
        self.assertEqual(code, 0, report["problems"])
        self.assertEqual(report["copied"], [])
        _integrity, counts = tpt_home._db_table_counts(dest)
        self.assertEqual(counts, {"messages": 4})

    def test_conflict_aborts_before_anything_copies(self):
        dest = write(os.path.join(self.home, "setups", "bitunix",
                                  "ltc-long.json"),
                     '{"id": "different"}\n')
        code, report = self.migrate()
        self.assertEqual(code, 1)
        self.assertTrue(report["problems"])
        with open(dest) as f:
            self.assertEqual(f.read(), '{"id": "different"}\n')
        # Nothing else copied either.
        self.assertFalse(os.path.exists(
            os.path.join(self.home, "state", "last-run.json")))

    def test_migrate_refuses_while_monitor_lock_held(self):
        legacy_state = os.path.join(self.repo, "data", "state")
        fd = runlock.acquire(legacy_state, timeout=0)
        self.assertIsNotNone(fd)
        try:
            code, report = self.migrate()
        finally:
            runlock.release(fd)
        self.assertEqual(code, 1)
        self.assertTrue(any("lock held" in p
                            for p in report["problems"]))
        self.assertFalse(os.path.exists(
            os.path.join(self.home, "setups", "bitunix",
                         "ltc-long.json")))

    def test_no_legacy_data_creates_empty_layout(self):
        empty_repo = os.path.join(self.tmp.name, "empty-repo")
        os.makedirs(empty_repo)
        code, report = tpt_home.migrate(home=self.home,
                                        repo=empty_repo)
        self.assertEqual(code, 0, report["problems"])
        self.assertFalse(report["legacy_detected"])
        code, report = tpt_home.doctor(home=self.home,
                                       repo=empty_repo)
        self.assertEqual(code, 0, report["problems"])


class CliTests(TptHomeCase):
    def run_cli(self, *args, env=None):
        full_env = dict(os.environ)
        full_env.pop("TPT_HOME", None)
        full_env.update(env or {})
        return subprocess.run(
            [sys.executable, CLI] + list(args),
            capture_output=True, text=True, timeout=60, env=full_env)

    def test_cli_doctor_migrate_doctor(self):
        proc = self.run_cli("doctor", "--home", self.home,
                            "--repo", self.repo)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("TPT_HOME: %s" % self.home, proc.stdout)
        proc = self.run_cli("migrate", "--dry-run", "--home",
                            self.home, "--repo", self.repo)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("dry-run: nothing written", proc.stdout)
        self.assertFalse(os.path.exists(self.home))
        proc = self.run_cli("migrate", "--home", self.home,
                            "--repo", self.repo)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        proc = self.run_cli("doctor", "--home", self.home,
                            "--repo", self.repo, "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_close_cli_refuses_path_outside_tpt_home(self):
        outside = write(os.path.join(self.tmp.name, "stray.json"),
                        '{"id": "stray"}\n')
        proc = subprocess.run(
            [sys.executable,
             os.path.join(EXECUTION_DIR, "close.py"), outside,
             "--tpt-home", self.home, "--dry-run"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "refused")
        self.assertIn("$TPT_HOME/setups/bitunix/", out["reason"])

    def test_cli_env_home_resolution(self):
        proc = self.run_cli("migrate", "--repo", self.repo,
                            env={"TPT_HOME": self.home})
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("from env TPT_HOME", proc.stdout)
        self.assertTrue(os.path.exists(
            os.path.join(self.home, "setups", "bitunix",
                         "ltc-long.json")))


if __name__ == "__main__":
    unittest.main()
