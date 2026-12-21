"""Outbox configuration: paths and settings, env-overridable.

User-file paths resolve under TPT_HOME (lib/paths.py, ADR-0025),
outside the repo: state/ for the handoff and outbox database,
setups/ for setup files, config/ for the non-secret defaults.
A specific env override (TPT_HANDOFF, TPT_OUTBOX_DB, ...) still
wins over the TPT_HOME-derived default. The journal host and its
data dir are deploy-time choices for the REMOTE journal host (not
local user files); they are env-overridable. No secrets live here;
publisher credentials come from the environment (or a credentials
file outside the repo and outside TPT_HOME) and are never logged.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from lib import paths  # noqa: E402  (TPT_HOME resolver)

TPT_HOME = paths.tpt_home()

# The monitor handoff the watcher reads after each run.
HANDOFF_PATH = os.environ.get("TPT_HANDOFF") or paths.handoff_path()

# The outbox SQLite file (runtime state, gitignored).
OUTBOX_DB = os.environ.get("TPT_OUTBOX_DB") or paths.outbox_db()

# Bitunix setup files (active and completed).
BITUNIX_SETUPS_DIR = os.environ.get("TPT_BITUNIX_SETUPS") or paths.setups_dir("bitunix")

# Global Bitunix leverage defaults (for the margin / test-trade rule).
BITUNIX_DEFAULTS = os.environ.get("TPT_BITUNIX_DEFAULTS") or paths.bitunix_defaults_file()

# Display timezone config (anchor display; beside the defaults in config/).
DISPLAY_TIMEZONE = os.environ.get("TPT_DISPLAY_TIMEZONE") or paths.display_timezone_file()

# Channels to publish to. Empty by default: publishers stay OFF until
# credentials arrive (Discord webhook URL, Telegram bot token + chat ID).
# Comma-separated, e.g. "discord,telegram".
CHANNELS = [c.strip() for c in os.environ.get("TPT_CHANNELS", "").split(",")
            if c.strip()]

# Publisher credentials (env only, never in the repo, never logged).
DISCORD_WEBHOOK_URL = os.environ.get("TPT_DISCORD_WEBHOOK_URL", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TPT_TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TPT_TELEGRAM_CHAT_ID", "")

# Journal host (SSH) and data dir on it. Defaults are placeholders until
# the hostname and deploy pipeline are settled; override with env.
JOURNAL_HOST = os.environ.get("TPT_JOURNAL_HOST", "hobby-vm")
JOURNAL_DATA_DIR = os.environ.get("TPT_JOURNAL_DATA_DIR", "/opt/journal/data")
