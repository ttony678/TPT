#!/usr/bin/env python3
"""Chart bootstrap/doctor: the fresh-clone entry point (ADR-0026).

    python3 chart/bootstrap.py init    # create $TPT_HOME/chart dirs
    python3 chart/bootstrap.py doctor  # read-only health report

init creates only directories ($TPT_HOME/chart and renders/). It
never creates drawings.json/setups.json/prefs.json: the store
creates them on demand, and an empty file would block the Space
seed migration, which applies per file only while absent. It never
overwrites or deletes anything, so re-running is a no-op.

doctor is read-only. It verifies the packaged core (files present,
theme parses, vendored library non-empty), reports the resolved
TPT_HOME (lib/paths.py, ADR-0025) and the state of $TPT_HOME/chart
user files, refuses a repo chart/data dir (user files never live
in the repo), and prints sha256 fingerprints of the core files
plus render() so a Space wrapper sync can prove its verbatim copy
and its PORTED_FROM stamp match this core. Exit 0 healthy,
1 problems found (each named), 2 usage error. --json for machines,
--home to check a specific TPT_HOME (testing / another deployment).
"""

import ast
import hashlib
import json
import os
import sys

CHART_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(CHART_DIR)
CORE_DIR = os.path.join(CHART_DIR, "core")
CORE_FILES = (
    "analysis_chart.py",
    "chart_store.py",
    "chart_sync.py",
    "theme.json",
    os.path.join("vendor", "lightweight-charts-4.2.0.standalone.js"),
)
USER_JSON = ("drawings.json", "setups.json", "prefs.json")
USER_OPTIONAL = ("cache.db", "catalog.json", ".sync-manifest.json")


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def render_sha(core_dir=CORE_DIR):
    """sha256 of render()'s source segment: the PORTED_FROM stamp a
    Space wrapper's JS port is checked against (one render source)."""
    path = os.path.join(core_dir, "analysis_chart.py")
    with open(path) as f:
        src = f.read()
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name == "render":
            segment = ast.get_source_segment(src, node)
            return hashlib.sha256(segment.encode()).hexdigest()
    raise ValueError("render() not found in " + path)


def resolve_home(home=None):
    if home:
        return os.path.abspath(os.path.expanduser(home))
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)
    from lib import paths
    return paths.tpt_home()


def init(home=None):
    """Create $TPT_HOME/chart (+ renders/). Dirs only, idempotent."""
    chart = os.path.join(resolve_home(home), "chart")
    created = []
    for sub in ("", "renders"):
        path = os.path.join(chart, sub) if sub else chart
        if not os.path.isdir(path):
            os.makedirs(path)
            created.append(path)
    return {"ok": True, "chart_dir": chart, "created": created}


def doctor(home=None, repo_root=REPO_ROOT):
    problems = []
    core_dir = os.path.join(repo_root, "chart", "core")
    fingerprints = {}
    for rel in CORE_FILES:
        path = os.path.join(core_dir, rel)
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            problems.append("core file missing or empty: chart/core/" + rel)
        else:
            fingerprints[rel] = _sha256(path)
    theme = os.path.join(core_dir, "theme.json")
    if os.path.isfile(theme):
        try:
            with open(theme) as f:
                json.load(f)
        except Exception as e:
            problems.append("theme.json does not parse: %s" % e)
    try:
        fingerprints["render()"] = render_sha(core_dir)
    except Exception as e:
        problems.append(str(e))
    if os.path.isdir(os.path.join(repo_root, "chart", "data")):
        problems.append(
            "chart/data exists in the repo: user files belong under "
            "$TPT_HOME/chart, never in the clone (ADR-0025/0026)")
    resolved = resolve_home(home)
    chart = os.path.join(resolved, "chart")
    user_files = {}
    if not os.path.isdir(chart):
        problems.append(
            "$TPT_HOME/chart missing (%s): run chart/bootstrap.py init"
            % chart)
    else:
        for name in USER_JSON + USER_OPTIONAL:
            path = os.path.join(chart, name)
            user_files[name] = os.path.isfile(path)
            if name in USER_JSON and user_files[name]:
                try:
                    with open(path) as f:
                        json.load(f)
                except Exception as e:
                    problems.append("%s does not parse: %s" % (name, e))
    return {
        "ok": not problems,
        "tpt_home": resolved,
        "chart_dir": chart,
        "user_files": user_files,
        "core_sha256": fingerprints,
        "problems": problems,
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    home = None
    if "--home" in argv:
        i = argv.index("--home")
        if i + 1 >= len(argv):
            print("usage: bootstrap.py init|doctor [--home DIR] [--json]",
                  file=sys.stderr)
            return 2
        home = argv[i + 1]
        del argv[i:i + 2]
    if len(argv) != 1 or argv[0] not in ("init", "doctor"):
        print("usage: bootstrap.py init|doctor [--home DIR] [--json]",
              file=sys.stderr)
        return 2
    result = init(home) if argv[0] == "init" else doctor(home)
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    elif argv[0] == "init":
        print("chart dir: " + result["chart_dir"])
        for path in result["created"]:
            print("created: " + path)
        if not result["created"]:
            print("already initialized, nothing created")
    else:
        print("TPT_HOME: " + result["tpt_home"])
        print("chart dir: " + result["chart_dir"])
        for name, present in sorted(result["user_files"].items()):
            print("  %s: %s" % (name, "present" if present else "absent"))
        for rel, sha in sorted(result["core_sha256"].items()):
            print("  sha256 %s %s" % (sha, rel))
        for problem in result["problems"]:
            print("PROBLEM: " + problem)
        print("doctor: " + ("ok" if result["ok"] else "problems found"))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
