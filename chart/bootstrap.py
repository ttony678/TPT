#!/usr/bin/env python3
"""Chart bootstrap/doctor: the fresh-clone entry point (ADR-0026).

    python3 chart/bootstrap.py init    # create $TPT_HOME/chart dirs
    python3 chart/bootstrap.py doctor  # read-only health report

init creates only the $TPT_HOME/chart directory. It
never creates drawings.json/setups.json/prefs.json: the store
creates them on demand, and an empty file would block the Space
seed migration, which applies per file only while absent. It never
overwrites or deletes anything, so re-running is a no-op.

TPT_REPO, when set, must validate as this clone (ADR-0041);
unset derives from this file. doctor is read-only. It verifies the packaged core (files present,
theme parses, vendored library non-empty) and the chart/app
wrapper template (manifest present and every manifest sha256
byte-identical to the file on disk: template == Space == hosted
is proven by those hashes, chart/docs/adr/render-removal.md),
reports the resolved TPT_HOME (lib/paths.py, ADR-0025) and the
state of $TPT_HOME/chart user files, refuses a repo chart/data
dir (user files never live in the repo), and prints sha256
fingerprints of the core files so a Space wrapper sync can prove
its verbatim copy matches this core. Exit 0 healthy,
1 problems found (each named), 2 usage error. --json for machines,
--home to check a specific TPT_HOME (testing / another deployment).
"""

import importlib.util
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


def manifest_problems(repo_root=REPO_ROOT):
    """(file count, problems): every chart/app/TEMPLATE.json
    per-file sha256 verified against the bytes on disk. This
    manifest byte-identity is the sync proof for template ==
    Space == hosted now that render() and its PORTED_FROM stamp
    are gone (chart/docs/adr/render-removal.md)."""
    manifest_path = os.path.join(
        repo_root, "chart", "app", "TEMPLATE.json")
    if not os.path.isfile(manifest_path):
        return 0, [
            "chart/app/TEMPLATE.json missing: the Space wrapper "
            "template is how a fresh clone recreates the Chart "
            "Space (chart/app/README.md)"]
    try:
        with open(manifest_path) as f:
            manifest = json.load(f)
    except Exception as e:
        return 0, ["chart/app/TEMPLATE.json unreadable: %s" % e]
    files = manifest.get("files", {})
    problems = []
    space_dir = os.path.join(repo_root, "chart", "app", "space")
    for relpath, expected in sorted(files.items()):
        path = os.path.join(space_dir, relpath)
        if not os.path.isfile(path):
            problems.append(
                "chart/app template file missing: " + relpath)
        elif _sha256(path) != expected:
            problems.append(
                "chart/app template %s sha256 differs from "
                "TEMPLATE.json manifest: re-package "
                "(chart/app/template.py package)" % relpath)
    return len(files), problems

def resolve_home(home=None):
    if home:
        return os.path.abspath(os.path.expanduser(home))
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)
    from lib import paths
    return paths.tpt_home()

def init(home=None):
    """Create $TPT_HOME/chart. Dirs only, idempotent."""
    chart = os.path.join(resolve_home(home), "chart")
    created = []
    if not os.path.isdir(chart):
        os.makedirs(chart)
        created.append(chart)
    return {"ok": True, "chart_dir": chart, "created": created}

def _tpt_repo_problems(repo_root):
    """Explicit TPT_REPO must be a clone and be this clone;
    unset derives (in-clone callers unchanged, ADR-0041)."""
    raw = (os.environ.get("TPT_REPO") or "").strip()
    if not raw:
        return []
    spec = importlib.util.spec_from_file_location(
        "tpt_paths", os.path.join(REPO_ROOT, "lib", "paths.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        resolved = module.validate_repo(raw)
    except module.TptRepoError as e:
        return [str(e)]
    if resolved != os.path.abspath(repo_root):
        return ["TPT_REPO %s does not match the clone running "
                "chart bootstrap %s: run it from $TPT_REPO or fix "
                "TPT_REPO (ADR-0041)"
                % (resolved, os.path.abspath(repo_root))]
    return []

def doctor(home=None, repo_root=REPO_ROOT):
    problems = _tpt_repo_problems(repo_root)
    app_template_files = 0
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
    app_template_files, manifest_issues = manifest_problems(repo_root)
    problems += manifest_issues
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
        "tpt_repo": os.path.abspath(repo_root),
        "repo_source": ("env TPT_REPO" if (os.environ.get(
            "TPT_REPO") or "").strip() else
            "derived from chart/bootstrap.py location "
            "(TPT_REPO unset)"),
        "tpt_home": resolved,
        "chart_dir": chart,
        "user_files": user_files,
        "core_sha256": fingerprints,
        "app_template_files": app_template_files,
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
        print("TPT_REPO: %s (source: %s)"
              % (result["tpt_repo"], result["repo_source"]))
        print("TPT_HOME: " + result["tpt_home"])
        print("chart dir: " + result["chart_dir"])
        for name, present in sorted(result["user_files"].items()):
            print("  %s: %s" % (name, "present" if present else "absent"))
        for rel, sha in sorted(result["core_sha256"].items()):
            print("  sha256 %s %s" % (sha, rel))
        print("  app template: %d files (chart/app/)"
              % result["app_template_files"])
        for problem in result["problems"]:
            print("PROBLEM: " + problem)
        print("doctor: " + ("ok" if result["ok"] else "problems found"))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
