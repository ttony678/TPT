#!/usr/bin/env python3
"""TPT_HOME doctor / migrate (ADR-0025).

User files live under TPT_HOME (lib/paths.py), outside the repo.
This CLI is the explicit, one-time bridge from the legacy repo
layout (<repo>/data/...) and the standing health check after it:

  python3 execution/tpt_home.py doctor  [--home DIR] [--repo DIR]
  python3 execution/tpt_home.py migrate [--dry-run]
                                        [--home DIR] [--repo DIR]

doctor (read-only, writes nothing): reports the resolved TPT_HOME,
which layout dirs are missing, which optional config files are
absent, and whether legacy repo data exists that has not landed in
TPT_HOME yet (missing or hash-mismatched). Exit 0 only when the
layout is complete and every migratable legacy file is present in
TPT_HOME with matching content; exit 1 otherwise, with each missing
piece named. Optional config (bitunix-defaults.json,
display-timezone.json, ignore-ibkr) is reported but never required:
absence is a valid configuration.

migrate: creates the layout, then COPIES each migratable legacy
file to its TPT_HOME destination and verifies it (sha256 for plain
files; SQLite backup API + integrity check + table row counts for
.db files, so a live outbox copy is consistent). It never deletes
or modifies the source, never overwrites a destination whose
content differs (a conflict aborts the whole run before anything
copies), and skips destinations already identical, so re-running
is safe. File mtimes are preserved (the journal resolves leverage
defaults by defaults-file mtime versus setup creation time).
--dry-run prints the same plan and writes nothing.

The real migration holds the monitor run lock in both the legacy
state dir and the new state dir for the copy, so no monitor run,
creation, edit, or deploy can interleave; if either lock is held
it refuses and copies nothing. Outbox watcher/worker/sync do not
take that lock, so the cutover still pauses their crons (see
README, TPT_HOME cutover). Lock files, SQLite sidecars, committed
examples/, and anything secret-looking never copy; each is listed
as skipped with its reason.
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile

EXECUTION_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(EXECUTION_DIR)
sys.path.insert(0, os.path.join(ROOT, "lib"))
import paths  # noqa: E402  (lib/paths.py, the TPT_HOME resolver)
import runlock  # noqa: E402  (lib/runlock.py, the monitor run lock)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_db(path):
    return path.endswith(".db")


def _db_table_counts(path):
    """{table: row count} plus integrity, read-only. Raises
    sqlite3.Error on a corrupt/unreadable database."""
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {}
        for table in tables:
            counts[table] = conn.execute(
                'SELECT COUNT(*) FROM "%s"' % table.replace('"', '""')
            ).fetchone()[0]
        return integrity, counts
    finally:
        conn.close()


def scan_legacy(repo=None):
    """Every legacy file/dir under <repo>/data, classified.

    Returns (entries, skipped): entries are dicts {source, rel,
    dest_rel, kind: file|dir}; skipped are {source, rel, reason}
    for paths that must not migrate (locks, sidecars, examples,
    secrets, unknown top-level entries, symlinks)."""
    data_dir = paths.legacy_data_dir(repo)
    entries, skipped = [], []
    if not os.path.isdir(data_dir):
        return entries, skipped
    for root, dirs, files in os.walk(data_dir):
        dirs.sort()
        for name in sorted(dirs + files):
            source = os.path.join(root, name)
            rel = os.path.relpath(source, data_dir)
            is_dir = os.path.isdir(source) and not os.path.islink(source)
            if os.path.islink(source):
                skipped.append({"source": source, "rel": rel,
                                "reason": "symlink; not followed"})
                continue
            dest_rel = paths.legacy_destination(rel)
            if dest_rel is None:
                # A directory whose children may still migrate (e.g.
                # setups/ itself, or setups/bitunix/examples is a
                # leaf) is only reported when it is a file or an
                # examples/secret/lock leaf.
                if is_dir and not rel.replace(os.sep, "/").endswith(
                        "examples"):
                    continue
                skipped.append({"source": source, "rel": rel,
                                "reason": _skip_reason(rel)})
                continue
            entries.append({"source": source, "rel": rel,
                            "dest_rel": dest_rel,
                            "kind": "dir" if is_dir else "file"})
    return entries, skipped


def _skip_reason(rel):
    name = os.path.basename(rel)
    if name in paths.LOCK_FILENAMES or name.endswith(".lock"):
        return "lock file; runtime coordination, never copied"
    if name.endswith(("-wal", "-shm", "-journal")):
        return "sqlite sidecar; captured by the .db backup copy"
    if "examples" in rel.split(os.sep):
        return "committed example fixture; stays in the repo"
    if name in (".env", "credentials.json", "credentials.env") \
            or name.endswith((".pem", ".key")):
        return "secret-looking file; stays in secure storage, never copied"
    return "no TPT_HOME mapping; reported, never guessed"


def _classify(entry, home):
    """One legacy entry against its destination: status is
    copy | identical | conflict | present_db (existing .db, never
    overwritten) | mkdir | dir_present."""
    dest = os.path.join(home, entry["dest_rel"])
    entry = dict(entry, dest=dest)
    if entry["kind"] == "dir":
        entry["status"] = "dir_present" if os.path.isdir(dest) else "mkdir"
        return entry
    if os.path.islink(dest):
        entry["status"] = "conflict"
        entry["detail"] = "destination is a symlink"
        return entry
    if not os.path.exists(dest):
        entry["status"] = "copy"
        return entry
    if _is_db(entry["source"]):
        # An existing destination database is never overwritten: it
        # may already be the live one. Report both sides' counts.
        entry["status"] = "present_db"
        try:
            entry["source_counts"] = _db_table_counts(entry["source"])[1]
            entry["dest_counts"] = _db_table_counts(dest)[1]
        except sqlite3.Error as e:
            entry["status"] = "conflict"
            entry["detail"] = "database unreadable: %s" % e
        return entry
    if _sha256(entry["source"]) == _sha256(dest):
        entry["status"] = "identical"
    else:
        entry["status"] = "conflict"
        entry["detail"] = "destination exists with different content"
    return entry


def plan(home=None, repo=None, _source=None):
    """The full doctor/migrate picture, read-only."""
    home_explicit = bool(home)
    home = os.path.abspath(os.path.expanduser(home)) if home \
        else paths.tpt_home()
    layout = paths.layout_dirs(home)
    missing_dirs = [d for d in layout if not os.path.isdir(d)]
    optional_missing = [
        os.path.join(home, "config", name)
        for name in paths.CONFIG_FILES
        if not os.path.exists(os.path.join(home, "config", name))]
    entries, skipped = scan_legacy(repo)
    classified = [_classify(e, home) for e in entries]
    return {
        "tpt_home": home,
        "tpt_home_source": (_source or ("--home" if home_explicit
                            else ("env TPT_HOME"
                                  if (os.environ.get("TPT_HOME") or "").strip()
                                  else "default ~/tpt_user_files"))),
        "repo": os.path.abspath(repo) if repo else paths.repo_root(),
        "legacy_data_dir": paths.legacy_data_dir(repo),
        "legacy_detected": bool(entries or skipped),
        "missing_dirs": missing_dirs,
        "optional_config_missing": optional_missing,
        "entries": classified,
        "skipped": skipped,
    }


def doctor(home=None, repo=None):
    """(exit_code, report). Exit 0 only when the layout is complete
    and no legacy file is missing from, or mismatched in, TPT_HOME."""
    report = plan(home=home, repo=repo)
    problems = []
    for d in report["missing_dirs"]:
        problems.append("missing layout dir: %s" % d)
    for e in report["entries"]:
        if e["status"] == "copy":
            problems.append("legacy file not in TPT_HOME: %s -> %s"
                            % (e["source"], e["dest"]))
        elif e["status"] == "conflict":
            problems.append("conflict: %s -> %s (%s)"
                            % (e["source"], e["dest"],
                               e.get("detail", "different content")))
    report["problems"] = problems
    report["ok"] = not problems
    return (0 if report["ok"] else 1), report


def _copy_verified(entry):
    """Copy one file to its destination and verify. Plain files:
    byte copy + sha256 match + mtime preserved. .db files: SQLite
    backup API (consistent even if a writer is mid-transaction) +
    integrity check + identical table row counts."""
    source, dest = entry["source"], entry["dest"]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=".%s." % os.path.basename(dest), suffix=".tmp",
        dir=os.path.dirname(dest))
    os.close(fd)
    try:
        if _is_db(source):
            src = sqlite3.connect("file:%s?mode=ro" % source, uri=True)
            try:
                dst = sqlite3.connect(tmp)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            integrity, counts = _db_table_counts(tmp)
            if integrity != "ok":
                raise RuntimeError(
                    "copied database fails integrity_check: %s" % integrity)
            _, source_counts = _db_table_counts(source)
            if counts != source_counts:
                raise RuntimeError(
                    "copied database row counts %r != source %r"
                    % (counts, source_counts))
        else:
            shutil.copyfile(source, tmp)
            if _sha256(tmp) != _sha256(source):
                raise RuntimeError("sha256 mismatch after copy")
        shutil.copystat(source, tmp)
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def migrate(home=None, repo=None, dry_run=False):
    """(exit_code, report). See the module docstring: copy +
    verify, never delete, never overwrite differing content,
    conflict aborts before anything copies."""
    report = plan(home=home, repo=repo)
    conflicts = [e for e in report["entries"]
                 if e["status"] == "conflict"]
    report["dry_run"] = dry_run
    report["copied"] = []
    report["created_dirs"] = []
    if conflicts:
        report["ok"] = False
        report["problems"] = [
            "conflict: %s -> %s (%s); nothing copied"
            % (e["source"], e["dest"], e.get("detail", "different content"))
            for e in conflicts]
        return 1, report
    if dry_run:
        report["ok"] = True
        report["problems"] = []
        return 0, report

    home = report["tpt_home"]
    # Hold the monitor lock on both sides for the copy. The legacy
    # lock only exists when there is legacy state; the new lock
    # keeps a new-code monitor/creation/edit out mid-migration.
    os.makedirs(paths.state_dir(home), exist_ok=True)
    lock_fds = []
    try:
        legacy_state = os.path.join(report["legacy_data_dir"], "state")
        for lock_dir in (legacy_state, paths.state_dir(home)):
            if not os.path.isdir(lock_dir):
                continue
            fd = runlock.acquire(lock_dir, timeout=0.0)
            if fd is None:
                report["ok"] = False
                report["problems"] = [
                    "monitor lock held in %s; a run/creation/edit is "
                    "in progress, nothing copied" % lock_dir]
                return 1, report
            lock_fds.append(fd)
        # Re-plan under the locks: the pre-lock plan may be stale.
        report = plan(home=home, repo=repo,
                      _source=report["tpt_home_source"])
        report["dry_run"] = False
        report["copied"] = []
        report["created_dirs"] = []
        conflicts = [e for e in report["entries"]
                     if e["status"] == "conflict"]
        if conflicts:
            report["ok"] = False
            report["problems"] = [
                "conflict: %s -> %s (%s); nothing copied"
                % (e["source"], e["dest"],
                   e.get("detail", "different content"))
                for e in conflicts]
            return 1, report
        for d in paths.layout_dirs(home):
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
                report["created_dirs"].append(d)
        for e in report["entries"]:
            if e["status"] == "mkdir":
                os.makedirs(e["dest"], exist_ok=True)
                report["created_dirs"].append(e["dest"])
            elif e["status"] == "copy":
                _copy_verified(e)
                report["copied"].append(e["dest"])
        report["ok"] = True
        report["problems"] = []
        return 0, report
    finally:
        for fd in lock_fds:
            runlock.release(fd)


def _render(report, command):
    lines = []
    lines.append("TPT_HOME: %s (from %s)"
                 % (report["tpt_home"], report["tpt_home_source"]))
    lines.append("repo: %s" % report["repo"])
    lines.append("legacy data dir: %s (%s)"
                 % (report["legacy_data_dir"],
                    "detected" if report["legacy_detected"]
                    else "none"))
    for d in report["missing_dirs"]:
        lines.append("missing layout dir: %s" % d)
    for p in report["optional_config_missing"]:
        lines.append("optional config absent (valid): %s" % p)
    counts = {}
    for e in report["entries"]:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    if counts:
        lines.append("legacy entries: %s" % ", ".join(
            "%s=%d" % (k, counts[k]) for k in sorted(counts)))
    for e in report["entries"]:
        if e["status"] in ("copy", "conflict", "mkdir"):
            verb = {"copy": "copy", "conflict": "CONFLICT",
                    "mkdir": "mkdir"}[e["status"]]
            lines.append("%s %s -> %s" % (verb, e["source"], e["dest"]))
        elif e["status"] == "present_db":
            lines.append("database already present, not overwritten: "
                         "%s (source rows %r, dest rows %r)"
                         % (e["dest"], e.get("source_counts"),
                            e.get("dest_counts")))
    for s in report["skipped"]:
        lines.append("skip %s (%s)" % (s["source"], s["reason"]))
    if command == "migrate":
        for d in report.get("created_dirs") or []:
            lines.append("created dir: %s" % d)
        for p in report.get("copied") or []:
            lines.append("copied+verified: %s" % p)
        if report.get("dry_run"):
            lines.append("dry-run: nothing written")
    for p in report.get("problems") or []:
        lines.append("PROBLEM: %s" % p)
    lines.append("%s: %s" % (command, "ok" if report.get("ok")
                             else "NOT OK"))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("doctor", "migrate"))
    ap.add_argument("--dry-run", action="store_true",
                    help="migrate only: print the plan, write nothing")
    ap.add_argument("--home", default=None,
                    help="TPT_HOME override (default: env TPT_HOME, "
                         "else ~/tpt_user_files)")
    ap.add_argument("--repo", default=None,
                    help="repo root holding legacy data/ (default: "
                         "env TPT_REPO, else this clone)")
    ap.add_argument("--json", action="store_true",
                    help="print the report as JSON")
    args = ap.parse_args(argv)
    try:
        return _main(args, ap)
    except paths.TptRepoError as e:
        print("PROBLEM: %s" % e, file=sys.stderr)
        return 1


def _main(args, ap):
    if args.command == "doctor":
        if args.dry_run:
            ap.error("doctor is read-only; --dry-run is migrate-only")
        code, report = doctor(home=args.home, repo=args.repo)
    else:
        code, report = migrate(home=args.home, repo=args.repo,
                               dry_run=args.dry_run)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(_render(report, args.command))
    return code


if __name__ == "__main__":
    sys.exit(main())
