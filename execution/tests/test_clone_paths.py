"""TPT_REPO + TPT_HOME path derivation (ADR-0025, ADR-0041).

User files live outside the repo under one home, resolved by
lib/paths.py: env TPT_HOME wins, else ~/tpt_user_files. Code paths
still derive from the clone root. These tests pin both halves so a
future change that puts user files back under the repo (data/...,
hidden_files, a hardcoded workspace layout) fails loudly here.

Run from the trading goal dir:
    python3 tests/test_clone_paths.py
"""
import importlib
import os
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import ROOT, load_lib, load_monitor

monitor = load_monitor()
health = load_lib("health")
paths = load_lib("paths")

sys.path.insert(0, ROOT)
from outbox import config as outbox_config


class TestClonePaths(unittest.TestCase):
    def test_monitor_setup_dirs_under_tpt_home(self):
        home = paths.tpt_home()
        self.assertEqual(monitor.BITUNIX_SETUPS,
                         os.path.join(home, "setups", "bitunix"))
        self.assertEqual(monitor.IBKR_SETUPS,
                         os.path.join(home, "setups", "ibkr"))

    def test_monitor_state_dir_under_tpt_home(self):
        home = paths.tpt_home()
        self.assertEqual(monitor.DEFAULT_HIDDEN,
                         os.path.join(home, "state"))
        self.assertEqual(health.DEFAULT_HIDDEN,
                         os.path.join(home, "state"))
        self.assertEqual(monitor.IGNORE_IBKR_FLAG,
                         os.path.join(home, "config", "ignore-ibkr"))
        self.assertEqual(
            monitor.BITUNIX_DEFAULTS_FILE,
            os.path.join(home, "config", "bitunix-defaults.json"))

    def test_health_root_is_clone_root(self):
        # health.py lives in <root>/lib/, so its ROOT is the repo
        # root (code only; no user file resolves under it).
        self.assertEqual(health.ROOT, ROOT)
        self.assertEqual(paths.repo_root(), ROOT)

    def test_no_hardcoded_workspace_layout(self):
        for path in (monitor.BITUNIX_SETUPS, monitor.IBKR_SETUPS,
                     monitor.DEFAULT_HIDDEN, health.DEFAULT_HIDDEN,
                     monitor.IGNORE_IBKR_FLAG,
                     monitor.BITUNIX_DEFAULTS_FILE):
            self.assertNotIn("custom-connectors", path)
            self.assertNotIn("hidden_files", path)
            self.assertNotIn(os.path.join("data", "setups"), path)
            self.assertNotIn(os.path.join("data", "state"), path)

    def test_outbox_config_defaults_under_tpt_home(self):
        home = paths.tpt_home()
        self.assertEqual(outbox_config.HANDOFF_PATH,
                         os.path.join(home, "state", "last-run.json"))
        self.assertEqual(outbox_config.OUTBOX_DB,
                         os.path.join(home, "state", "outbox.db"))
        self.assertEqual(outbox_config.BITUNIX_SETUPS_DIR,
                         os.path.join(home, "setups", "bitunix"))
        self.assertEqual(outbox_config.BITUNIX_DEFAULTS,
                         os.path.join(home, "config",
                                      "bitunix-defaults.json"))
        self.assertEqual(outbox_config.DISPLAY_TIMEZONE,
                         os.path.join(home, "config",
                                      "display-timezone.json"))

    def test_outbox_config_env_overrides(self):
        # Specific env overrides still win over TPT_HOME defaults.
        env = {"TPT_HANDOFF": "/tmp/handoff.json",
               "TPT_OUTBOX_DB": "/tmp/outbox.db",
               "TPT_BITUNIX_SETUPS": "/tmp/setups",
               "TPT_BITUNIX_DEFAULTS": "/tmp/defaults.json"}
        with mock.patch.dict(os.environ, env):
            importlib.reload(outbox_config)
            try:
                self.assertEqual(outbox_config.HANDOFF_PATH,
                                 "/tmp/handoff.json")
                self.assertEqual(outbox_config.OUTBOX_DB,
                                 "/tmp/outbox.db")
                self.assertEqual(outbox_config.BITUNIX_SETUPS_DIR,
                                 "/tmp/setups")
                self.assertEqual(outbox_config.BITUNIX_DEFAULTS,
                                 "/tmp/defaults.json")
            finally:
                importlib.reload(outbox_config)

    def test_tpt_home_env_wins_and_default_is_generic(self):
        self.assertEqual(paths.tpt_home({"TPT_HOME": "/tmp/th"}),
                         "/tmp/th")
        self.assertEqual(paths.tpt_home({"TPT_HOME": "~/th"}),
                         os.path.expanduser("~/th"))
        self.assertEqual(paths.tpt_home({}),
                         os.path.expanduser("~/tpt_user_files"))
        # Empty counts as unset, never the cwd.
        self.assertEqual(paths.tpt_home({"TPT_HOME": "  "}),
                         os.path.expanduser("~/tpt_user_files"))

    def test_layout_dirs_cover_the_five_subdirs(self):
        home = "/tmp/th"
        dirs = paths.layout_dirs(home)
        for name in ("setups", "chart", "journal", "state", "config"):
            self.assertIn(os.path.join(home, name), dirs)
        self.assertIn(os.path.join(home, "setups", "bitunix",
                                   "completed"), dirs)
        self.assertIn(os.path.join(home, "state", "handoffs"), dirs)

    def test_tpt_repo_unset_derives_from_clone(self):
        # Existing in-clone callers unchanged: no new env required.
        self.assertEqual(paths.tpt_repo({}), ROOT)
        self.assertEqual(paths.repo_root({}), ROOT)
        self.assertIn("derived", paths.repo_source({}))
        self.assertEqual(paths.tpt_repo({"TPT_REPO": "  "}), ROOT)

    def test_tpt_repo_explicit_valid_clone_wins(self):
        self.assertEqual(paths.tpt_repo({"TPT_REPO": ROOT}), ROOT)
        self.assertEqual(paths.repo_source({"TPT_REPO": ROOT}),
                         "env TPT_REPO")

    def test_tpt_repo_required_missing_fails_loud(self):
        # Hosted/external processes must not guess the clone.
        with self.assertRaises(paths.TptRepoError) as ctx:
            paths.tpt_repo({}, require=True)
        self.assertIn("TPT_REPO is unset", str(ctx.exception))
        with self.assertRaises(paths.TptRepoError):
            paths.repo_root({"TPT_REPO": ""}, require=True)

    def test_tpt_repo_invalid_fails_loud_never_guesses(self):
        with self.assertRaises(paths.TptRepoError) as ctx:
            paths.tpt_repo({"TPT_REPO": "/tmp/does-not-exist-tpt"})
        self.assertIn("not a directory", str(ctx.exception))
        # A real directory that is not a clone root: markers named.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(paths.TptRepoError) as ctx:
                paths.tpt_repo({"TPT_REPO": tmp})
            self.assertIn("not a TPT clone", str(ctx.exception))
            self.assertIn("lib", str(ctx.exception))
        # A subdirectory of the clone is not the clone root.
        with self.assertRaises(paths.TptRepoError):
            paths.tpt_repo({"TPT_REPO": os.path.join(ROOT, "lib")})


if __name__ == "__main__":
    unittest.main()
