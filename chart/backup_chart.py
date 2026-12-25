#!/usr/bin/env python3
"""Back up the chart user files with counts (Epic 7.1).

Copies drawings.json / setups.json / prefs.json /
watchlist.json (Epic 7.5; absent in older backups) from
$TPT_HOME/chart into a timestamped directory with a manifest
(per-file sha256 + row counts), then verifies the copy by
re-reading it. Read-only on the source; refuses to overwrite
an existing backup. This is the before-picture for the Epic 7
storage switch: Tony sees before counts, after counts and the
backup location before approving the live switch.

Usage: python3 chart/backup_chart.py [--home DIR] [--dest DIR]
       python3 chart/backup_chart.py --restore BACKUP_DIR [--home DIR]
Default dest: $TPT_HOME/chart-backups/<UTC timestamp>/
Restore verifies manifest hashes first, writes only files the
backup carries (an older backup without watchlist.json leaves
the current watchlist alone), atomically per file.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "core"))
import chart_store  # noqa: E402

FILES = ("drawings.json", "setups.json", "prefs.json",
         "watchlist.json")


def counts(chart_dir):
    out = {}
    for name in FILES:
        path = os.path.join(chart_dir, name)
        if not os.path.isfile(path):
            out[name] = None
            continue
        with open(path, "rb") as f:
            raw = f.read()
        entry = {"sha256": hashlib.sha256(raw).hexdigest(),
                 "bytes": len(raw)}
        try:
            data = json.loads(raw)
        except ValueError:
            entry["rows"] = None
            out[name] = entry
            continue
        if name == "drawings.json":
            entry["rows"] = len(data.get("drawings", []))
            entry["nextId"] = data.get("nextId")
        elif name == "setups.json":
            entry["rows"] = len(data.get("setups", []))
            entry["nextId"] = data.get("nextId")
        elif name == "watchlist.json":
            symbols = data.get("symbols")
            entry["rows"] = (len(symbols)
                             if isinstance(symbols, list) else None)
        else:
            entry["rows"] = None
            entry["hasIndicators"] = data.get("indicators") is not None
            entry["hasLastView"] = data.get("lastView") is not None
        out[name] = entry
    return out


def backup(home=None, dest=None):
    src = chart_store.chart_dir(home)
    if not os.path.isdir(src):
        raise SystemExit("no chart dir at %s" % src)
    if dest is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = os.path.join(os.path.dirname(src), "chart-backups", stamp)
    if os.path.exists(dest):
        raise SystemExit("backup dest already exists: %s" % dest)
    before = counts(src)
    os.makedirs(dest)
    for name in FILES:
        path = os.path.join(src, name)
        if os.path.isfile(path):
            shutil.copy2(path, os.path.join(dest, name))
    after = counts(dest)
    if after != before:
        raise SystemExit(
            "backup verification failed: counts differ\n"
            "before=%s\nafter=%s" % (before, after))
    manifest = {"source": src, "dest": dest,
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "files": before}
    with open(os.path.join(dest, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    return manifest


def restore(src, home=None):
    """Restore a backup into $TPT_HOME/chart. Verifies every
    carried file against the manifest before writing anything;
    files the backup does not carry (older backup, no
    watchlist.json) are left exactly as they are."""
    import tempfile
    manifest_path = os.path.join(src, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise SystemExit("no manifest.json in %s" % src)
    with open(manifest_path) as f:
        manifest = json.load(f)
    carried = {}
    for name in FILES:
        entry = (manifest.get("files") or {}).get(name)
        path = os.path.join(src, name)
        if entry is None:
            continue  # not carried: leave current file alone
        if not os.path.isfile(path):
            raise SystemExit("backup missing %s" % name)
        with open(path, "rb") as f:
            raw = f.read()
        if hashlib.sha256(raw).hexdigest() != entry.get("sha256"):
            raise SystemExit(
                "backup %s does not match manifest hash; "
                "nothing restored" % name)
        carried[name] = raw
    dest = chart_store.chart_dir(home)
    os.makedirs(dest, exist_ok=True)
    for name, raw in carried.items():
        fd, tmp = tempfile.mkstemp(dir=dest, prefix=name + ".",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.replace(tmp, os.path.join(dest, name))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return {"restored": sorted(carried), "dest": dest,
            "counts": counts(dest)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--home", help="TPT_HOME (default: resolver)")
    ap.add_argument("--dest", help="backup directory (must not exist)")
    ap.add_argument("--restore", metavar="BACKUP_DIR",
                    help="restore this backup instead of backing up")
    args = ap.parse_args()
    if args.restore:
        print(json.dumps(restore(args.restore, home=args.home),
                         indent=2))
        return
    manifest = backup(home=args.home, dest=args.dest)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
