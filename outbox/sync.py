"""Sync job: copy setup files + images and the outbox mirror to the
journal host, read-only.

- Setup files and images: rsync from the Bitunix setups dir (active and
  completed/) to the journal data dir's setups/. Files are never edited
  on the journal host; the sync is one-way.
- Bitunix defaults (bitunix-defaults.json) and the display timezone
  config (display-timezone.json): copied to the journal data
  dir, so the journal can resolve leverage and margin for setups that do
  not declare one (same rule as the monitor: declared, then the default).
- Outbox .db: copied with SQLite's backup API to a temp file first, so
  the copy is consistent even if the watcher writes during the sync,
  then rsynced to the journal data dir as outbox.db. The journal app
  opens it read-only per request, so replacing the file is safe.
- synced.json: written to the journal data dir with the sync timestamp
  (PT) and counts, so the journal header can show "synced at".

The journal host and data dir are the deploy-time choices (config:
TPT_JOURNAL_HOST, TPT_JOURNAL_DATA_DIR). --dest syncs to a local
directory instead, for testing without touching the host.

Run: python3 sync.py [--dry-run] [--dest DIR]
"""

import argparse
import os
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The repo root (outbox/ lives at the repo root). The local staging dir
# for the journal payload is <root>/data/journal.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from journal import lib
from lib import atomic, runlock
from outbox import config


def _run(cmd, dry_run=False):
    """Run a command, printing it first. Raises on failure."""
    print(" ".join(cmd))
    if dry_run:
        return
    subprocess.run(cmd, check=True)


def backup_sqlite(src_db, tmp_path):
    """Copy a SQLite database with the backup API (consistent even while
    the watcher writes). src_db must exist."""
    src = sqlite3.connect("file:%s?mode=ro" % src_db, uri=True)
    dst = sqlite3.connect(tmp_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def count_setups(setups_dir):
    """Count setup JSON files (active + completed) and image files."""
    n_json, n_img = 0, 0
    for sub in ("", "completed"):
        d = os.path.join(setups_dir, sub) if sub else setups_dir
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if name.endswith(".json"):
                n_json += 1
            elif name.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
                n_img += 1
    return n_json, n_img


def sync(setups_dir, outbox_db, host, data_dir, dry_run=False, dest=None,
         defaults_file=None, timezone_file=None):
    """Sync under an exclusive lock (Batch H P2): two overlapping
    syncs rsync --delete into the same staging dir and host dir,
    so interleaved runs could mirror a half-assembled stage or
    delete each other's files. The second sync fails loudly
    instead of interleaving; the next scheduled sync (30m)
    recovers. Lock file sits beside the staging dir."""
    if dry_run:
        # Dry-run writes nothing; it must not block on (or
        # block) a real sync.
        return _sync_locked(setups_dir, outbox_db, host, data_dir,
                            dry_run=True, dest=dest,
                            defaults_file=defaults_file, timezone_file=timezone_file)
    stage = dest or os.path.join(ROOT, "data", "journal")
    lock_dir = os.path.dirname(os.path.abspath(stage))
    os.makedirs(lock_dir, exist_ok=True)
    lock_name = ".%s.sync.lock" % os.path.basename(
        os.path.abspath(stage))
    fd = runlock.acquire(lock_dir, timeout=0.0, filename=lock_name)
    if fd is None:
        raise RuntimeError(
            "another outbox sync is already running (lock %s); "
            "refusing to interleave, next scheduled sync recovers"
            % os.path.join(lock_dir, lock_name))
    try:
        return _sync_locked(setups_dir, outbox_db, host, data_dir,
                            dry_run=dry_run, dest=dest,
                            defaults_file=defaults_file, timezone_file=timezone_file)
    finally:
        runlock.release(fd)


def _sync_locked(setups_dir, outbox_db, host, data_dir, dry_run=False,
                 dest=None, defaults_file=None, timezone_file=None):
    """Sync to the journal host (host:data_dir) or a local dest dir.
    Returns the sync metadata dict.

    The payload is assembled into a local staging dir first: dest
    (testing) or <root>/data/journal (the local mirror of the journal
    host's data dir). In host mode the staging dir is then rsynced to
    the host data dir (with --delete), so data/journal/ is a true
    local mirror of what the journal host holds."""
    n_json, n_img = count_setups(setups_dir)
    stage = dest or os.path.join(ROOT, "data", "journal")
    setups_stage = os.path.join(stage, "setups")
    db_stage = os.path.join(stage, "outbox.db")
    meta_stage = os.path.join(stage, "synced.json")
    if not dry_run:
        os.makedirs(setups_stage, exist_ok=True)
    if dest is None:
        _run(["ssh", host, "mkdir", "-p", data_dir], dry_run)

    # 1. Setup files + images (rsync, one-way, deletes mirror removals).
    _run(["rsync", "-a", "--delete", setups_dir + "/", setups_stage],
         dry_run)

    # 1b. Bitunix defaults, so the journal can resolve leverage/margin.
    if defaults_file and os.path.exists(defaults_file):
        if not dry_run:
            atomic.atomic_copy_file(
                defaults_file, os.path.join(stage, "bitunix-defaults.json"))
        print("copy %s -> %s" % (defaults_file, os.path.join(stage, "bitunix-defaults.json")))
    else:
        print("no defaults file, skipping")

    # 1c. Display timezone config, so journal anchor display
    # converts stored UTC through the same zone as the monitor.
    if timezone_file and os.path.exists(timezone_file):
        if not dry_run:
            atomic.atomic_copy_file(
                timezone_file,
                os.path.join(stage, "display-timezone.json"))
        print("copy %s -> %s" % (
            timezone_file,
            os.path.join(stage, "display-timezone.json")))
    else:
        print("no display timezone file, skipping")

    # 2. Outbox .db via the backup API, then copy into the stage.
    if os.path.exists(outbox_db):
        if dry_run:
            print("copy %s -> %s" % (outbox_db, db_stage))
        else:
            fd, tmp = tempfile.mkstemp(prefix="outbox-", suffix=".db")
            os.close(fd)
            try:
                backup_sqlite(outbox_db, tmp)
                atomic.atomic_copy_file(tmp, db_stage)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            print("copy %s -> %s" % (tmp, db_stage))
    else:
        print("no outbox db at %s, skipping" % outbox_db)

    # 3. Sync metadata, so the journal header shows "synced at".
    meta = {
        "synced_at": lib.pt_now().isoformat(),
        "setups": n_json,
        "images": n_img,
        "outbox": os.path.exists(outbox_db),
    }
    if not dry_run:
        # No trailing newline: byte-identical to the direct write.
        atomic.atomic_write_json(meta_stage, meta, trailing_newline=False)
    print("write %s" % meta_stage)

    # 4. In host mode, rsync the staged payload to the journal host
    # (with --delete, so the host mirrors the stage exactly), then fix
    # ownership so the journal app (user `apps`) can read the synced
    # files. rsync -a preserves the source ownership (root) and modes,
    # which the app cannot read; without this the journal 502s once a
    # real outbox.db lands.
    if dest is None:
        _run(["rsync", "-a", "--delete", stage + "/",
              "%s:%s" % (host, data_dir)], dry_run)
        _run(["ssh", host, "chown", "-R", "apps:apps", data_dir], dry_run)

    print("synced: %d setups, %d images, outbox=%s" % (
        n_json, n_img, meta["outbox"]))
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--setups-dir", default=config.BITUNIX_SETUPS_DIR)
    ap.add_argument("--outbox-db", default=config.OUTBOX_DB)
    ap.add_argument("--defaults-file", default=config.BITUNIX_DEFAULTS)
    ap.add_argument("--timezone-file", default=config.DISPLAY_TIMEZONE)
    ap.add_argument("--host", default=config.JOURNAL_HOST)
    ap.add_argument("--data-dir", default=config.JOURNAL_DATA_DIR)
    ap.add_argument("--dest", default=None,
                    help="local directory to sync to (testing, no SSH)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    sync(args.setups_dir, args.outbox_db, args.host, args.data_dir,
         dry_run=args.dry_run, dest=args.dest,
         defaults_file=args.defaults_file,
         timezone_file=args.timezone_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
