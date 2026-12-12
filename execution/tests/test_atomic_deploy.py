#!/usr/bin/env python3
"""Tests for atomic state writes and the deploy pull lock.

lib/atomic.py writes state files via temp file + fsync + os.replace,
so a crash mid-write leaves the previous file byte-intact and readers
never see torn content. execution/deploy_pull.py pulls only under
the monitor run lock, so a deploy cannot create a mixed-version run.

Run:
    python3 tests/test_atomic_deploy.py
"""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_lib, load_monitor  # noqa: E402

load_monitor()  # puts lib/ and execution/ on sys.path
atomic = load_lib("atomic")
store = load_lib("setup")
runlock = load_lib("runlock")
import deploy_pull  # noqa: E402  (execution/deploy_pull.py)


class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tpt-atomic-test-")
        self.addCleanup(self._rmtree)
        self.path = os.path.join(self.tmp, "state.json")

    def _rmtree(self):
        for name in os.listdir(self.tmp):
            os.unlink(os.path.join(self.tmp, name))
        os.rmdir(self.tmp)

    def leftovers(self):
        return [n for n in os.listdir(self.tmp) if n.endswith(".tmp")]

    def test_successful_write_replaces_content(self):
        atomic.atomic_write_text(self.path, "old\n")
        atomic.atomic_write_json(self.path, {"a": 1})
        with open(self.path) as f:
            self.assertEqual(f.read(), '{\n  "a": 1\n}\n')
        self.assertEqual(self.leftovers(), [])

    def test_failure_mid_write_leaves_original_intact(self):
        atomic.atomic_write_text(self.path, "original\n")

        def boom(f):
            f.write(b"partial torn content")
            raise RuntimeError("simulated crash mid-write")

        with self.assertRaises(RuntimeError):
            atomic.atomic_write(self.path, boom)
        with open(self.path) as f:
            self.assertEqual(f.read(), "original\n")
        self.assertEqual(self.leftovers(), [])

    def test_unserializable_json_touches_nothing(self):
        atomic.atomic_write_text(self.path, "original\n")
        with self.assertRaises(TypeError):
            atomic.atomic_write_json(self.path, {"a": object()})
        with open(self.path) as f:
            self.assertEqual(f.read(), "original\n")
        self.assertEqual(self.leftovers(), [])

    def test_permissions_preserved_and_new_file_mode(self):
        atomic.atomic_write_text(self.path, "x")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o644)
        os.chmod(self.path, 0o600)
        atomic.atomic_write_text(self.path, "y")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_copy_file_atomic_and_mode(self):
        src = os.path.join(self.tmp, "src.json")
        atomic.atomic_write_text(src, '{"k": 1}\n')
        os.chmod(src, 0o640)
        dst = os.path.join(self.tmp, "dst.json")
        atomic.atomic_copy_file(src, dst)
        with open(dst) as f:
            self.assertEqual(f.read(), '{"k": 1}\n')
        self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o640)
        self.assertEqual(self.leftovers(), [])

    def test_save_setup_dry_run_writes_nothing(self):
        setup = {"id": "x", "status": "watching"}
        store.save_setup(self.path, setup, dry_run=True)
        self.assertFalse(os.path.exists(self.path))
        store.save_setup(self.path, setup, dry_run=False)
        with open(self.path) as f:
            self.assertEqual(json.load(f), setup)
        # Dry-run over an existing file leaves it byte-intact.
        with open(self.path, "rb") as f:
            before = f.read()
        store.save_setup(self.path, {"id": "y"}, dry_run=True)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)


class DeployPullTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tpt-deploy-test-")
        self.addCleanup(self._rmtree)
        self.lock_dir = os.path.join(self.tmp, "state")
        os.makedirs(self.lock_dir)
        self.calls = []

    def _rmtree(self):
        for root, dirs, files in os.walk(self.tmp, topdown=False):
            for name in files:
                os.unlink(os.path.join(root, name))
            for name in dirs:
                os.rmdir(os.path.join(root, name))
        os.rmdir(self.tmp)

    def fake_runner(self, returncode=0, branch="main", dirty=""):
        def run(cmd, **kw):
            self.calls.append(cmd)
            self.kwargs = kw
            if "rev-parse" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=branch + "\n")
            if "status" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=dirty)
            return subprocess.CompletedProcess(cmd, returncode)
        return run

    def pull(self, **kw):
        kw.setdefault("repo_root", self.tmp)
        kw.setdefault("lock_dir", self.lock_dir)
        kw.setdefault("lock_timeout", 0.3)
        kw.setdefault("runner", self.fake_runner())
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return deploy_pull.deploy_pull(**kw)

    def assert_lock_free(self):
        fd = runlock.acquire(self.lock_dir, timeout=0)
        self.assertIsNotNone(fd)
        runlock.release(fd)

    def test_lock_free_pulls_and_releases(self):
        self.assertEqual(self.pull(), 0)
        self.assertIn(["git", "-C", self.tmp, "pull", "--ff-only"],
                      self.calls)
        self.assert_lock_free()

    def test_lock_held_past_bound_no_pull(self):
        fd = runlock.acquire(self.lock_dir, timeout=0)
        self.assertIsNotNone(fd)
        try:
            self.assertEqual(self.pull(), 1)
        finally:
            runlock.release(fd)
        self.assertEqual(self.calls, [])

    def test_lock_released_on_pull_failure(self):
        self.assertEqual(self.pull(runner=self.fake_runner(128)), 128)
        self.assert_lock_free()

    def test_lock_released_when_git_missing(self):
        def no_git(cmd, **kw):
            raise OSError("git not found")
        self.assertEqual(self.pull(runner=no_git), 2)
        self.assert_lock_free()


if __name__ == "__main__":
    unittest.main()
