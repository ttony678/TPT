"""Journal app configuration: paths and settings, env-overridable.

The journal runs on the journal host and reads only the synced data dir
(setup files + images, the outbox mirror .db, the Bitunix defaults, and
synced.json). It holds no secrets and writes nothing. All paths default
to the data dir; override with env for testing.
"""

import os

# Synced data dir on the journal host (written by the sync job).
DATA_DIR = os.environ.get("TPT_JOURNAL_DATA_DIR", "/opt/journal/data")

# Inside the data dir.
SETUPS_DIR = os.path.join(DATA_DIR, "setups")
OUTBOX_DB = os.path.join(DATA_DIR, "outbox.db")
DEFAULTS_FILE = os.path.join(DATA_DIR, "bitunix-defaults.json")
SYNCED_FILE = os.path.join(DATA_DIR, "synced.json")

# Scratch band (USD) for the outcome rule. A setting, not a hardcoded
# number; the outbox jobs read the same value from their own config.
SCRATCH_BAND_USD = float(os.environ.get("TPT_SCRATCH_BAND_USD", "1.0"))

# Server bind address and port.
HOST = os.environ.get("TPT_JOURNAL_HOST", "127.0.0.1")
PORT = int(os.environ.get("TPT_JOURNAL_PORT", "8080"))

# A sync older than this many minutes shows in a warning color.
STALE_MINUTES = int(os.environ.get("TPT_JOURNAL_STALE_MINUTES", "35"))
