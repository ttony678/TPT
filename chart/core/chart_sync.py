"""VM side of the chart host/VM bridge (Dec 20 2026).

Platform fact (verified Dec 20, 2026): each Space runs on a
separate host/container with its own filesystem and DB, not the
agent VM filesystem. Same absolute paths are shadow copies, and
symlinks resolve inside the Space host, never reaching VM user
files: host writes to $TPT_HOME/chart never reach the VM
$TPT_HOME/chart. This bridge is the explicit export/import path,
hash- and conflict-checked, until a shared mount or hosted
server exists. Until the chart is hosted from
TPT itself, the host store is the operational truth for the chart
UI and the VM files are an exported mirror. This script is the
deterministic half of the bridge; the agent only carries bytes
between the Space actions and here:

    1. invoke exportChartFiles on the chart Space
    2. echo '<export json>' | python3 chart/core/chart_sync.py apply-export
    3. on "vm-ahead": python3 chart/core/chart_sync.py import-payload, invoke
       importChartFiles with it, then repeat 1-2 to refresh the
       manifest
    4. on "conflict": stop, overwrite nothing, surface it

Sync state is chart/.sync-manifest.json (hashes at last sync).
apply-export is a 3-way check per file (host export vs manifest
vs VM file), all-or-nothing across drawings/setups/prefs because
setups reference drawing ids:
  - only host changed (or first sync): write mirror, new manifest
  - only VM changed: "vm-ahead", write nothing (explicit import)
  - both changed differently: "conflict", write nothing
  - VM already equals host: adopt, refresh manifest
cache.db is never mirrored: regenerable, host-local.
Exit codes: 0 ok (synced/up-to-date/vm-ahead), 2 bad input,
3 conflict. Every outcome prints one JSON object.
"""

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from chart_store import (EXPORT_FILES, LEGACY_EXPORT_FILES,
                         resolve_home)  # noqa: E402

MANIFEST = ".sync-manifest.json"


def _sha256(raw):
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def _chart_dir(home):
    return os.path.join(home, "chart")


def _read_bytes(path):
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return f.read()


def _vm_hashes(home):
    return {name: _sha256(_read_bytes(os.path.join(_chart_dir(home), name)))
            for name in EXPORT_FILES}


def _read_manifest(home):
    raw = _read_bytes(os.path.join(_chart_dir(home), MANIFEST))
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    hashes = data.get("hashes") if isinstance(data, dict) else None
    if not isinstance(hashes, dict):
        return None
    return {name: hashes.get(name) for name in EXPORT_FILES}


def _write_atomic(path, raw):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path),
                               prefix=os.path.basename(path) + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_manifest(home, hashes, export):
    # Subset hashes (older export without watchlist) merge over
    # the previous manifest so untouched entries survive.
    previous = _read_manifest(home) or {}
    hashes = {**{n: previous.get(n) for n in EXPORT_FILES},
              **hashes}
    manifest = {
        "version": 1,
        "syncedAt": datetime.now(timezone.utc).isoformat()
        .replace("+00:00", "Z"),
        "source": "space-host-export",
        "hostChartDir": export.get("chartDir") if export else None,
        "exportedAt": export.get("exportedAt") if export else None,
        "hashes": hashes,
    }
    _write_atomic(os.path.join(_chart_dir(home), MANIFEST),
                  (json.dumps(manifest, indent=2) + "\n").encode())


def _unwrap(payload):
    """Accept the export object itself, or wrapped one level by an
    action-result envelope ({result: ...} / {export: ...})."""
    if isinstance(payload, dict) and "files" not in payload:
        for key in ("result", "export"):
            inner = payload.get(key)
            if isinstance(inner, dict) and "files" in inner:
                return inner
    return payload


def apply_export(export, home):
    """3-way mirror write. Returns (result_dict, exit_code)."""
    export = _unwrap(export)
    files = export.get("files") if isinstance(export, dict) else None
    # watchlist.json optional: an older export without it
    # leaves the VM watchlist file + manifest entry alone.
    if not isinstance(files, dict) or set(files) not in (
            set(EXPORT_FILES), set(LEGACY_EXPORT_FILES)):
        return {"status": "error",
                "error": "export needs drawings.json, setups.json, "
                         "prefs.json (watchlist.json optional)"}, 2
    names = [n for n in EXPORT_FILES if n in files]
    host = {}
    contents = {}
    for name in names:
        entry = files[name] or {}
        content = entry.get("content")
        claimed = entry.get("sha256")
        raw = content.encode("utf-8") if isinstance(content, str) else None
        if content is not None and not isinstance(content, str):
            return {"status": "error",
                    "error": f"{name} content must be text or null"}, 2
        if _sha256(raw) != claimed:
            return {"status": "error",
                    "error": f"{name} content does not match its "
                             "exported sha256; nothing written"}, 2
        host[name] = claimed
        contents[name] = raw
    vm_all = _vm_hashes(home)
    vm = {n: vm_all[n] for n in names}
    base_all = _read_manifest(home)
    base = ({n: base_all[n] for n in names}
            if base_all is not None else None)
    if vm == host:
        _write_manifest(home, host, export)
        return {"status": "up-to-date",
                "hashes": _read_manifest(home),
                "drawings": export.get("drawings"),
                "setups": export.get("setups")}, 0
    if base is None:
        # No manifest: first sync writes the mirror only into an
        # empty/absent VM chart dir. Pre-existing differing files
        # have unknown provenance: conflict, never overwrite.
        differing = [n for n in names
                     if vm[n] is not None and vm[n] != host[n]]
        if differing:
            return {"status": "conflict", "files": differing,
                    "error": "VM chart files exist with no sync "
                             "manifest and differ from the host "
                             "export; nothing overwritten"}, 3
        host_changed = [n for n in names if host[n] != vm[n]]
        vm_changed = []
    else:
        host_changed = [n for n in names if host[n] != base[n]]
        vm_changed = [n for n in names if vm[n] != base[n]]
    if host_changed and vm_changed:
        return {"status": "conflict",
                "hostChanged": host_changed, "vmChanged": vm_changed,
                "error": "both the Space host and the VM mirror "
                         "changed since the last sync; nothing "
                         "overwritten, reconcile manually"}, 3
    if vm_changed:
        return {"status": "vm-ahead", "vmChanged": vm_changed,
                "next": "run chart_sync.py import-payload, invoke "
                        "importChartFiles with it, then re-export "
                        "and apply-export to refresh the manifest"}, 0
    for name in names:
        path = os.path.join(_chart_dir(home), name)
        if contents[name] is None:
            if os.path.isfile(path):
                os.unlink(path)
        else:
            _write_atomic(path, contents[name])
    written_all = _vm_hashes(home)
    written = {n: written_all[n] for n in names}
    if written != host:
        return {"status": "error",
                "error": "mirror write did not verify against "
                         "exported hashes",
                "hashes": written, "expected": host}, 2
    _write_manifest(home, host, export)
    return {"status": "synced", "hashes": _read_manifest(home),
            "drawings": export.get("drawings"),
            "setups": export.get("setups"),
            "chartDir": _chart_dir(home)}, 0


def import_payload(home):
    """Args for importChartFiles: VM contents + manifest base
    hashes, so the host refuses if it changed since last sync."""
    base = _read_manifest(home)
    if base is None:
        return {"status": "error",
                "error": "no sync manifest; run an export sync "
                         "before importing"}, 2
    files = {}
    for name in EXPORT_FILES:
        raw = _read_bytes(os.path.join(_chart_dir(home), name))
        if raw is None:
            if name == "watchlist.json":
                continue  # older mirror: leave list alone
            return {"status": "error",
                    "error": f"{name} missing on the VM; whole-file "
                             "deletion import is not supported, "
                             "restore it or reconcile manually"}, 2
        files[name] = raw.decode("utf-8")
    return {"files": files,
            "baseHashes": {n: base[n] for n in files}}, 0


def check(home):
    vm = _vm_hashes(home)
    base = _read_manifest(home)
    if base is None:
        status = "no-manifest"
    elif vm == base:
        status = "clean"
    else:
        status = "vm-ahead"
    return {"status": status, "hashes": vm, "manifestHashes": base,
            "chartDir": _chart_dir(home)}, 0


def main(argv):
    home = resolve_home()
    args = list(argv)
    if "--home" in args:
        i = args.index("--home")
        home = os.path.abspath(os.path.expanduser(args[i + 1]))
        del args[i:i + 2]
    cmd = args[0] if args else ""
    if cmd == "apply-export":
        try:
            payload = json.load(sys.stdin)
        except Exception as e:
            print(json.dumps({"status": "error",
                              "error": f"stdin is not JSON: {e}"}))
            return 2
        result, code = apply_export(payload, home)
    elif cmd == "import-payload":
        result, code = import_payload(home)
    elif cmd == "check":
        result, code = check(home)
    else:
        print(json.dumps({"status": "error",
                          "error": "usage: chart_sync.py "
                                   "apply-export|import-payload|check "
                                   "[--home DIR]"}))
        return 2
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
