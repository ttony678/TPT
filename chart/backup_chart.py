#!/usr/bin/env python3
"""Back up the chart user files with counts (Epic 7.1).

Copies drawings.json / setups.json / prefs.json from
$TPT_HOME/chart into a timestamped directory with a manifest
(per-file sha256 + row counts), then verifies the copy by
re-reading it. Read-only on the source; refuses to overwrite
an existing backup. This is the before-picture for the Epic 7
storage switch: Tony sees before counts, after counts and the
backup location before approving the live switch.

Usage: python3 chart/backup_chart.py [--home DIR] [--dest DIR]
Default dest: $TPT_HOME/chart-backups/<UTC timestamp>/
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

FILES = ("drawings.json", "setups.json", "prefs.json")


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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--home", help="TPT_HOME (default: resolver)")
    ap.add_argument("--dest", help="backup directory (must not exist)")
    args = ap.parse_args()
    manifest = backup(home=args.home, dest=args.dest)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
