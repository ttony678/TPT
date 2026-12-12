"""Outbox configuration: paths and settings, env-overridable.

Defaults point at the clone's data/ dir (the repo root, derived from
this file's location: outbox/ lives at the repo root). The journal
host and data dir are the deploy-time choices; they are env-overridable
and flagged as open decisions until the hostname and deploy pipeline are
settled. No secrets live here; publisher credentials come from the
environment (or a credentials file outside the repo) and are never logged.
"""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The monitor handoff the watcher reads after each run.
HANDOFF_PATH = os.environ.get(
    "TPT_HANDOFF",
    os.path.join(ROOT, "data", "state", "last-run.json"))

# The outbox SQLite file (runtime state, gitignored).
OUTBOX_DB = os.environ.get(
    "TPT_OUTBOX_DB",
    os.path.join(ROOT, "data", "state", "outbox.db"))

# Bitunix setup files (active and completed).
BITUNIX_SETUPS_DIR = os.environ.get(
    "TPT_BITUNIX_SETUPS",
    os.path.join(ROOT, "data", "setups", "bitunix"))

# Global Bitunix leverage defaults (for the margin / test-trade rule).
BITUNIX_DEFAULTS = os.environ.get(
    "TPT_BITUNIX_DEFAULTS",
    os.path.join(ROOT, "data", "state", "bitunix-defaults.json"))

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

# Scratch band (USD) for the outcome rule. A setting, not a hardcoded
# number; the journal app reads the same value from its own config.
SCRATCH_BAND_USD = float(os.environ.get("TPT_SCRATCH_BAND_USD", "1.0"))
