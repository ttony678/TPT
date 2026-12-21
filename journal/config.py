"""Journal app configuration: paths and settings, env-overridable.

The journal reads only a synced data dir (setup files + images, the
outbox mirror .db, the Bitunix defaults, and synced.json). It holds
no secrets and writes nothing.

Which data dir, in order:
  1. TPT_JOURNAL_DATA_DIR, when set (the journal host's synced
     payload dir, e.g. /opt/journal/data);
  2. $TPT_HOME/journal, when TPT_HOME is set (the local mirror /
     sync staging dir on the agent VM, ADR-0025);
  3. /opt/journal/data (the journal host default, unchanged).
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from lib import paths  # noqa: E402  (TPT_HOME resolver)


def _data_dir():
    explicit = (os.environ.get("TPT_JOURNAL_DATA_DIR") or "").strip()
    if explicit:
        return explicit
    if (os.environ.get("TPT_HOME") or "").strip():
        return paths.journal_dir()
    return "/opt/journal/data"


# Synced data dir (written by the sync job).
DATA_DIR = _data_dir()

# Inside the data dir.
SETUPS_DIR = os.path.join(DATA_DIR, "setups")
OUTBOX_DB = os.path.join(DATA_DIR, "outbox.db")
DEFAULTS_FILE = os.path.join(DATA_DIR, "bitunix-defaults.json")
SYNCED_FILE = os.path.join(DATA_DIR, "synced.json")

# Server bind address and port.
HOST = os.environ.get("TPT_JOURNAL_HOST", "127.0.0.1")
PORT = int(os.environ.get("TPT_JOURNAL_PORT", "8080"))

# A sync older than this many minutes shows in a warning color.
STALE_MINUTES = int(os.environ.get("TPT_JOURNAL_STALE_MINUTES", "35"))
