"""TPT_HOME: the one resolver for every user-file path (ADR-0025).

User files (setup files, run state, the outbox database, journal
mirror, chart files, and non-secret config) live OUTSIDE the repo,
under one home directory, so `git clean -fdx` in the repo can never
remove them and a fresh clone never mixes code with trade state.

Resolution, in order:
  1. the TPT_HOME environment variable, when set and non-empty
     (`~` expands; a relative value resolves against the cwd);
  2. the generic default `~/tpt_user_files`.

Tony's deployment sets TPT_HOME=~/workspace/tpt_user_files in the
environment of every cron and interactive shell; that path is a
deployment choice and is never hardcoded here.

Layout under TPT_HOME:
  setups/<venue>/     setup files (+ completed/, images beside them)
  chart/              chart user files (drawings, reader state)
  journal/            local journal mirror / sync staging payload
  state/              last-run.json, handoffs/, run logs, locks,
                      outbox.db, outbox logs
  config/             bitunix-defaults.json, display-timezone.json,
                      ignore-ibkr flag (non-secret config only)

Secrets never live here: publisher/exchange credentials stay in the
existing secure storage (environment / credentials file outside the
repo and outside TPT_HOME) and are never copied by the migration.

Every caller resolves through these functions at call time (not an
import-time constant), so the environment of the running process is
the one source of truth. The legacy repo layout (`<repo>/data/...`)
is described here only so the doctor/migrate command can detect and
copy it; no runtime path resolves into the repo anymore.
"""

import os

ENV_VAR = "TPT_HOME"
DEFAULT_HOME = "~/tpt_user_files"

# Subdirectories of TPT_HOME, in layout order.
SUBDIRS = ("setups", "chart", "journal", "state", "config")
VENUES = ("bitunix", "ibkr")

# Non-secret config files that used to sit in data/state beside the
# run state; they now live in config/.
CONFIG_FILES = ("bitunix-defaults.json", "display-timezone.json",
                "ignore-ibkr")

# Lock files are runtime coordination, never user data worth copying:
# a copied lockfile is at best stale. The migration skips them and
# the doctor does not require them.
LOCK_FILENAMES = ("monitor.lock", "monitor-dry.lock",
                  ".journal.sync.lock")


def repo_root():
    """The repo (code) root: lib/ lives at the repo root. Code paths
    only; no user file resolves under here."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def tpt_home(env=None):
    """The resolved TPT_HOME for this process (absolute, ~ expanded).

    `env` is a mapping to read TPT_HOME from (testing); the default
    is os.environ. An empty/whitespace value counts as unset, so a
    cron that exports TPT_HOME= cannot silently point the system at
    the cwd."""
    environ = os.environ if env is None else env
    raw = (environ.get(ENV_VAR) or "").strip()
    return os.path.abspath(os.path.expanduser(raw or DEFAULT_HOME))


def _under(home, *parts):
    return os.path.join(home or tpt_home(), *parts)


def setups_dir(venue=None, home=None):
    """$TPT_HOME/setups, or one venue's dir under it."""
    if venue is None:
        return _under(home, "setups")
    return _under(home, "setups", venue)


def chart_dir(home=None):
    return _under(home, "chart")


def journal_dir(home=None):
    """The local journal mirror / sync staging dir. Its payload
    layout (setups/, outbox.db, synced.json, defaults copies) is the
    journal host's data-dir layout, unchanged."""
    return _under(home, "journal")


def state_dir(home=None):
    return _under(home, "state")


def config_dir(home=None):
    return _under(home, "config")


def bitunix_defaults_file(home=None):
    return _under(home, "config", "bitunix-defaults.json")


def display_timezone_file(home=None):
    return _under(home, "config", "display-timezone.json")


def ignore_ibkr_flag(home=None):
    return _under(home, "config", "ignore-ibkr")


def outbox_db(home=None):
    return _under(home, "state", "outbox.db")


def handoff_path(home=None):
    return _under(home, "state", "last-run.json")


def layout_dirs(home=None):
    """Every directory a complete TPT_HOME holds (doctor/migrate)."""
    home = home or tpt_home()
    dirs = [os.path.join(home, name) for name in SUBDIRS]
    for venue in VENUES:
        dirs.append(os.path.join(home, "setups", venue))
        dirs.append(os.path.join(home, "setups", venue, "completed"))
    dirs.append(os.path.join(home, "state", "handoffs"))
    return dirs


def legacy_data_dir(repo=None):
    """The pre-migration repo data dir, <repo>/data. Detection and
    migration source only; nothing resolves runtime paths here."""
    return os.path.join(repo or repo_root(), "data")


def legacy_destination(relpath):
    """Map one path relative to the legacy <repo>/data dir to its
    path relative to TPT_HOME, or None when it must not migrate.

    Mapping:
      setups/<venue>/...        -> setups/<venue>/...
        (examples/ excluded: committed fixtures, they stay in repo)
      journal/...               -> journal/... (mirror payload)
      state/<config file>       -> config/<config file>
      state/...                 -> state/... (logs, handoffs, db)
      .journal.sync.lock, */*.lock -> None (locks never migrate)
      anything else             -> None (reported, never guessed)
    """
    parts = [p for p in relpath.replace(os.sep, "/").split("/")
             if p and p != "."]
    if not parts:
        return None
    if parts[-1] in LOCK_FILENAMES or parts[-1].endswith(".lock"):
        return None
    # SQLite sidecars are captured by the backup-API copy of the .db
    # itself; copying them beside it would corrupt the snapshot.
    if parts[-1].endswith(("-wal", "-shm", "-journal")):
        return None
    # Secrets never migrate into TPT_HOME (they stay in secure
    # storage); a stray one in the legacy tree is reported, not copied.
    if (parts[-1] in (".env", "credentials.json", "credentials.env")
            or parts[-1].endswith((".pem", ".key"))):
        return None
    head, rest = parts[0], parts[1:]
    if head == "setups":
        if len(rest) >= 2 and rest[1] == "examples":
            return None
        if rest and rest[0] in VENUES:
            return os.path.join("setups", *rest)
        return None
    if head == "journal":
        return os.path.join("journal", *rest) if rest else "journal"
    if head == "state":
        if len(rest) == 1 and rest[0] in CONFIG_FILES:
            return os.path.join("config", rest[0])
        return os.path.join("state", *rest) if rest else "state"
    return None
