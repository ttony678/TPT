"""TPT_REPO + TPT_HOME: the one resolver for code/user paths
(ADR-0025, ADR-0031).

User files (setup files, run state, the outbox database, journal
mirror, chart files, and non-secret config) live OUTSIDE the repo,
under one home directory, so `git clean -fdx` in the repo can never
remove them and a fresh clone never mixes code with trade state.

TPT_REPO names the code clone for processes that do not live in
it (a hosted chart webapp invoking the CLIs, ADR-0031):
  1. the TPT_REPO environment variable, when set and non-empty
     (`~` expands; a relative value resolves against the cwd).
     It must validate as a TPT clone (marker files present);
     an explicit but invalid value fails loud, never guesses.
  2. unset: derived from this file's location (the clone the
     running code lives in), so existing crons/CLIs that run
     from the clone need no new env. Callers that require an
     explicit clone (hosted/external processes) pass
     require=True: missing TPT_REPO then fails loud too.

TPT_HOME resolution, in order:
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
HOME_ENV_VAR = ENV_VAR
REPO_ENV_VAR = "TPT_REPO"

# Marker files a directory must hold to count as a TPT clone.
# Deliberately code/entry points a hosted process invokes, not
# user files: TPT_REPO is code, TPT_HOME is data (ADR-0031).
REPO_MARKERS = ("README.md", "skill.md",
                os.path.join("lib", "paths.py"),
                os.path.join("execution", "bootstrap.py"),
                os.path.join("execution", "monitor.py"),
                os.path.join("chart", "core", "analysis_chart.py"))


class TptRepoError(RuntimeError):
    """TPT_REPO missing (when required) or not a TPT clone."""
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


def _derived_repo_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def validate_repo(path, source=REPO_ENV_VAR):
    """Absolute path if `path` is a TPT clone, else TptRepoError
    naming what is wrong. Never guesses a nearby clone."""
    resolved = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(resolved):
        raise TptRepoError(
            "%s %s is not a directory: point %s at the TPT clone "
            "(code), with user files under TPT_HOME (ADR-0031)"
            % (source, resolved, REPO_ENV_VAR))
    missing = [m for m in REPO_MARKERS
               if not os.path.isfile(os.path.join(resolved, m))]
    if missing:
        raise TptRepoError(
            "%s %s is not a TPT clone (missing %s): point %s at "
            "the clone root, not a parent/subdirectory (ADR-0031)"
            % (source, resolved, ", ".join(missing), REPO_ENV_VAR))
    return resolved


def tpt_repo(env=None, require=False):
    """The resolved TPT_REPO clone root (absolute, ~ expanded).

    Explicit env wins and must validate as a clone. Unset derives
    from this file's location (existing in-clone callers unchanged),
    unless require=True (hosted/external processes that must not
    guess): then missing/empty TPT_REPO raises TptRepoError."""
    environ = os.environ if env is None else env
    raw = (environ.get(REPO_ENV_VAR) or "").strip()
    if raw:
        return validate_repo(raw)
    if require:
        raise TptRepoError(
            "%s is unset: this process must be told where the TPT "
            "clone is; set %s=<clone> and TPT_HOME=<user files> "
            "(ADR-0031)" % (REPO_ENV_VAR, REPO_ENV_VAR))
    return _derived_repo_root()


def repo_source(env=None):
    """Where tpt_repo() gets its answer, for doctor reports."""
    environ = os.environ if env is None else env
    if (environ.get(REPO_ENV_VAR) or "").strip():
        return "env TPT_REPO"
    return "derived from lib/paths.py location (TPT_REPO unset)"


def repo_root(env=None, require=False):
    """The repo (code) root: TPT_REPO when set (validated), else
    derived (lib/ lives at the repo root). Code paths only; no
    user file resolves under here."""
    return tpt_repo(env=env, require=require)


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
