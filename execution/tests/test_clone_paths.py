"""Clone-root path derivation (Dec 11, 2026, TPT source-of-truth migration).

Every runtime path derives from the clone root (the parent of the
execution dir), never from a hardcoded ~/workspace layout:

- the monitor's default setup dirs are <root>/data/setups/<venue>
  and its default state dir is <root>/data/state (lib/health.py);
- the outbox config's defaults are the same clone-relative paths.

These tests pin the derivation so a future path change that reverts
to the old workspace layout (custom-connectors/.../setups,
goals/.../hidden_files) fails loudly here first.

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

sys.path.insert(0, ROOT)
from outbox import config as outbox_config


class TestClonePaths(unittest.TestCase):
    def test_monitor_setup_dirs_under_clone_data(self):
        self.assertEqual(monitor.BITUNIX_SETUPS,
                         os.path.join(ROOT, "data", "setups", "bitunix"))
        self.assertEqual(monitor.IBKR_SETUPS,
                         os.path.join(ROOT, "data", "setups", "ibkr"))

    def test_monitor_state_dir_under_clone_data(self):
        self.assertEqual(monitor.DEFAULT_HIDDEN,
                         os.path.join(ROOT, "data", "state"))
        self.assertEqual(health.DEFAULT_HIDDEN,
                         os.path.join(ROOT, "data", "state"))

    def test_health_root_is_clone_root(self):
        # health.py lives in <root>/lib/, so its ROOT is the repo root.
        self.assertEqual(health.ROOT, ROOT)

    def test_no_hardcoded_workspace_layout(self):
        for path in (monitor.BITUNIX_SETUPS, monitor.IBKR_SETUPS,
                     monitor.DEFAULT_HIDDEN, health.DEFAULT_HIDDEN):
            self.assertNotIn("custom-connectors", path)
            self.assertNotIn("hidden_files", path)
            self.assertTrue(path.startswith(ROOT),
                            "%s is not under the clone root" % path)

    def test_outbox_config_defaults_under_clone_data(self):
        self.assertEqual(outbox_config.HANDOFF_PATH,
                         os.path.join(ROOT, "data", "state", "last-run.json"))
        self.assertEqual(outbox_config.OUTBOX_DB,
                         os.path.join(ROOT, "data", "state", "outbox.db"))
        self.assertEqual(outbox_config.BITUNIX_SETUPS_DIR,
                         os.path.join(ROOT, "data", "setups", "bitunix"))
        self.assertEqual(outbox_config.BITUNIX_DEFAULTS,
                         os.path.join(ROOT, "data", "state",
                                      "bitunix-defaults.json"))

    def test_outbox_config_env_overrides(self):
        # Env overrides still win over the clone-relative defaults.
        env = {"TPT_HANDOFF": "/tmp/handoff.json",
               "TPT_OUTBOX_DB": "/tmp/outbox.db",
               "TPT_BITUNIX_SETUPS": "/tmp/setups",
               "TPT_BITUNIX_DEFAULTS": "/tmp/defaults.json"}
        with mock.patch.dict(os.environ, env):
            importlib.reload(outbox_config)
            try:
                self.assertEqual(outbox_config.HANDOFF_PATH,
                                 "/tmp/handoff.json")
                self.assertEqual(outbox_config.OUTBOX_DB, "/tmp/outbox.db")
                self.assertEqual(outbox_config.BITUNIX_SETUPS_DIR,
                                 "/tmp/setups")
                self.assertEqual(outbox_config.BITUNIX_DEFAULTS,
                                 "/tmp/defaults.json")
            finally:
                importlib.reload(outbox_config)


if __name__ == "__main__":
    unittest.main()
