"""Sync job: copy setup files + images and the outbox mirror to the
journal host, read-only.

- Setup files and images: rsync from the Bitunix setups dir (active and
  completed/) to the journal data dir's setups/. Files are never edited
  on the journal host; the sync is one-way.
- Bitunix defaults (bitunix-defaults.json): copied to the journal data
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
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from journal import lib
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
         defaults_file=None):
    """Sync to the journal host (host:data_dir) or a local dest dir.
    Returns the sync metadata dict."""
    n_json, n_img = count_setups(setups_dir)
    if dest:
        target = dest
        setups_target = os.path.join(dest, "setups")
        db_target = os.path.join(dest, "outbox.db")
        meta_target = os.path.join(dest, "synced.json")
        if not dry_run:
            os.makedirs(setups_target, exist_ok=True)
        rsync_dest = None
    else:
        target = "%s:%s" % (host, data_dir)
        setups_target = "%s:%s/setups/" % (host, data_dir)
        db_target = "%s:%s/outbox.db" % (host, data_dir)
        meta_target = "%s:%s/synced.json" % (host, data_dir)
        _run(["ssh", host, "mkdir", "-p", data_dir + "/setups"], dry_run)
        rsync_dest = target

    # 1. Setup files + images (rsync, one-way, deletes mirror removals).
    _run(["rsync", "-a", "--delete", setups_dir + "/",
          setups_target if dest else setups_target], dry_run)

    # 1b. Bitunix defaults, so the journal can resolve leverage/margin.
    if defaults_file and os.path.exists(defaults_file):
        if dest:
            if not dry_run:
                shutil.copyfile(defaults_file,
                                os.path.join(dest, "bitunix-defaults.json"))
            print("copy %s -> %s" % (defaults_file, os.path.join(dest, "bitunix-defaults.json")))
        else:
            _run(["rsync", "-a", defaults_file,
                  "%s:%s/bitunix-defaults.json" % (host, data_dir)], dry_run)
    else:
        print("no defaults file, skipping")

    # 2. Outbox .db via the backup API, then rsync the temp copy.
    tmp = None
    if os.path.exists(outbox_db):
        fd, tmp = tempfile.mkstemp(prefix="outbox-", suffix=".db")
        os.close(fd)
        if not dry_run:
            backup_sqlite(outbox_db, tmp)
        if dest:
            if not dry_run:
                shutil.copyfile(tmp, db_target)
            print("copy %s -> %s" % (tmp, db_target))
        else:
            _run(["rsync", "-a", tmp, db_target], dry_run)
        if tmp and not dry_run:
            os.unlink(tmp)
    else:
        print("no outbox db at %s, skipping" % outbox_db)

    # 3. Sync metadata, so the journal header shows "synced at".
    meta = {
        "synced_at": lib.pt_now().isoformat(),
        "setups": n_json,
        "images": n_img,
        "outbox": os.path.exists(outbox_db),
    }
    if dest:
        if not dry_run:
            with open(meta_target, "w") as f:
                json.dump(meta, f, indent=2)
        print("write %s" % meta_target)
    else:
        if not dry_run:
            with tempfile.NamedTemporaryFile("w", suffix=".json",
                                            delete=False) as f:
                json.dump(meta, f, indent=2)
                tmpmeta = f.name
            _run(["rsync", "-a", tmpmeta, meta_target], dry_run)
            os.unlink(tmpmeta)
    # 4. Fix ownership on the journal host so the journal app (user
    # `apps`) can read the synced files. rsync -a preserves the source
    # ownership (root) and modes, which the app cannot read; without
    # this the journal 502s once a real outbox.db lands.
    if not dest:
        _run(["ssh", host, "chown", "-R", "apps:apps", data_dir], dry_run)

    print("synced: %d setups, %d images, outbox=%s" % (
        n_json, n_img, meta["outbox"]))
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--setups-dir", default=config.BITUNIX_SETUPS_DIR)
    ap.add_argument("--outbox-db", default=config.OUTBOX_DB)
    ap.add_argument("--defaults-file", default=config.BITUNIX_DEFAULTS)
    ap.add_argument("--host", default=config.JOURNAL_HOST)
    ap.add_argument("--data-dir", default=config.JOURNAL_DATA_DIR)
    ap.add_argument("--dest", default=None,
                    help="local directory to sync to (testing, no SSH)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    sync(args.setups_dir, args.outbox_db, args.host, args.data_dir,
         dry_run=args.dry_run, dest=args.dest,
         defaults_file=args.defaults_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
