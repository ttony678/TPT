#!/usr/bin/env python3
"""Chart Space app template: package | install | check.

The reference Chart Space wrapper (UI shell, panes, gestures,
actions, sync bridges) packaged as a template so a fresh clone can
recreate the same Space instead of re-deriving the wrapper from
core docs (which produced a visibly different UI, Dec 20 2026).
Core stays in chart/core/ and is never duplicated here: the
template's scripts/sync-core.sh copies it into the Space verbatim.

    # Refresh the template from a live Space source tree
    python3 chart/app/template.py package --space-dir <space source>

    # Materialize the template into a new Space source tree
    python3 chart/app/template.py install --target <space source> \
        --tpt-dir ~/workspace/tpt --tpt-home ~/workspace/tpt_user_files \
        --space-dir ~/workspace/ts-spaces/chart --name Chart --slug chart

    # Verify manifest hashes, placeholders, PORTED_FROM vs core
    python3 chart/app/template.py check

package copies an allowlist of wrapper files, replaces
deployment-specific paths with {{PLACEHOLDERS}}, and writes
TEMPLATE.json (per-file sha256, PORTED_FROM stamp, placeholders).
It refuses to package if a secret-shaped string or an unscrubbed
deployment path survives. install substitutes the placeholders for
the new deployment, refuses to overwrite existing files without
--force, and never writes package.json/space.json over a platform
scaffold (package.template.json / space.template.json are the
reference copies for the builder). Neither command creates a
Space, touches user files, or places a trade: creating the Space
is the Muse builder's job, following chart/app/README.md.
"""

import argparse
import hashlib
import json
import os
import re
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CHART_DIR = os.path.dirname(APP_DIR)
REPO_ROOT = os.path.dirname(CHART_DIR)
SPACE_TEMPLATE_DIR = os.path.join(APP_DIR, "space")
MANIFEST_PATH = os.path.join(APP_DIR, "TEMPLATE.json")

# Wrapper files that make up the Space. server/src/core/ is absent
# on purpose: it is the verbatim synced copy of chart/core/, made
# by scripts/sync-core.sh at install time, never a second source.
ALLOWLIST_FILES = (
    "bunfig.toml",
    "tsconfig.base.json",
    "client/build.mjs",
    "client/index.html",
    "client/tsconfig.json",
    "server/tsconfig.json",
    "server/src/actions.ts",
    "server/src/privileged.ts",
    "server/src/upstream-error.ts",
    "server/src/upstream-error.test.ts",
    "server/src/durable.ts",
    "server/src/durable.test.ts",
    "server/src/lastview.ts",
    "server/src/lastview.test.ts",
    "server/src/startup.ts",
    "server/src/startup.test.ts",
    "server/src/chartcache.ts",
    "server/src/chartcache.test.ts",
    "server/src/schema.ts",
    "server/src/shapes.ts",
    "server/src/chartload.ts",
    "server/src/chartload.test.ts",
    "server/src/user.ts",
    "server/src/userid.test.ts",
    "server/.generated/privileged.contract.ts",
    "scripts/sync-core.sh",
    "scripts/tpt_setups_rows.py",
)
ALLOWLIST_DIRS = (
    ("client/src", (".ts", ".tsx", ".css")),
    ("drizzle", (".sql",)),
)
ALLOWLIST_EXTRA = ("drizzle/meta/_journal.json",)

# Deployment path -> placeholder, applied in order (longest first).
# The join(homedir(), ...) forms are how the live wrapper spells
# the same paths in code; the template spells them as the
# placeholder string so install is a plain substitution.
SCRUB = (
    ('join(homedir(), "workspace", "tpt", "chart", "core")',
     'join("{{TPT_DIR}}", "chart", "core")'),
    ('join(homedir(), "workspace", "tpt_user_files")', '"{{TPT_HOME}}"'),
    ('join(homedir(), "workspace", "tpt")', '"{{TPT_DIR}}"'),
    ('os.path.expanduser("~/workspace/tpt_user_files")',
     'os.path.expanduser("{{TPT_HOME}}")'),
    ('os.path.expanduser("~/workspace/tpt")',
     'os.path.expanduser(os.environ.get("TPT_DIR") or "{{TPT_DIR}}")'),
    ('CORE="${TPT_CORE_DIR:-${HOME}/workspace/tpt/chart/core}"',
     'CORE="${TPT_CORE_DIR:-{{TPT_DIR}}/chart/core}"'),
    ('CORE="${HOME}/workspace/tpt/chart/core"',
     'CORE="${TPT_CORE_DIR:-{{TPT_DIR}}/chart/core}"'),
    ("~/workspace/ts-spaces/chart", "{{SPACE_DIR}}"),
    ("~/workspace/tpt_user_files", "{{TPT_HOME}}"),
    ("~/workspace/tpt", "{{TPT_DIR}}"),
    ("~/workspace/", "{{HOME}}/workspace/"),
    ("/home/hatch", "{{HOME}}"),
)

PLACEHOLDERS = {
    "{{TPT_DIR}}": "absolute path of the TPT clone on the agent VM",
    "{{TPT_HOME}}": "absolute path of the deployment TPT_HOME on the agent VM",
    "{{SPACE_DIR}}": "absolute path of this Space's source tree on the agent VM",
    "{{HOME}}": "agent VM home directory (comments only)",
    "{{SPACE_NAME}}": "Space display name (space.template.json only)",
    "{{SPACE_SLUG}}": "Space slug (space.template.json only)",
}

# Anything matching these after scrubbing stops packaging: the repo
# is public, so no secret values, chat/account ids, or unscrubbed
# deployment paths may enter the template.
FORBIDDEN = (
    re.compile(r"~/workspace/"),
    re.compile(r"/home/[a-z]"),
    re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    re.compile(r"(?i)(api[_-]?key|secret|password|bearer)\s*[:=]\s*['\"][^'\"]+['\"]"),
    re.compile(r"space-deps/"),
)


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _template_files(root=SPACE_TEMPLATE_DIR):
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            out.append(os.path.relpath(os.path.join(dirpath, name), root))
    return sorted(out)


def _ported_from(app_tsx_text):
    match = re.search(r"PORTED_FROM: render\(\) sha256 ([0-9a-f]{64})", app_tsx_text)
    return match.group(1) if match else None


def _core_render_sha():
    sys.path.insert(0, CHART_DIR)
    import bootstrap as chart_bootstrap

    return chart_bootstrap.render_sha()


def _scrub(text):
    for old, new in SCRUB:
        text = text.replace(old, new)
    return text


def _check_forbidden(relpath, text):
    problems = []
    for pattern in FORBIDDEN:
        if pattern.search(text):
            problems.append(
                "%s: forbidden pattern %r survives scrubbing" % (relpath, pattern.pattern)
            )
    return problems


def _package_template_json(space_dir):
    """Reference package.json with deployment file: specs replaced."""
    with open(os.path.join(space_dir, "package.json")) as f:
        pkg = json.load(f)
    pkg["name"] = "hatch-ts-space-{{SPACE_SLUG}}"
    for section in ("dependencies", "overrides"):
        for name, spec in list(pkg.get(section, {}).items()):
            if isinstance(spec, str) and spec.startswith("file:"):
                pkg[section][name] = "{{PLATFORM_SPEC:%s}}" % name
    return json.dumps(pkg, indent=2) + "\n"


def _space_template_json(space_dir):
    with open(os.path.join(space_dir, "space.json")) as f:
        space = json.load(f)
    space["name"] = "{{SPACE_NAME}}"
    space["slug"] = "{{SPACE_SLUG}}"
    space.pop("platformVersion", None)  # platform-owned, scaffold sets it
    return json.dumps(space, indent=2) + "\n"


def package(space_dir):
    space_dir = os.path.abspath(os.path.expanduser(space_dir))
    relpaths = list(ALLOWLIST_FILES) + list(ALLOWLIST_EXTRA)
    for subdir, suffixes in ALLOWLIST_DIRS:
        for name in sorted(os.listdir(os.path.join(space_dir, subdir))):
            if name.endswith(suffixes):
                relpaths.append(os.path.join(subdir, name))
    contents = {}
    problems = []
    for relpath in sorted(relpaths):
        with open(os.path.join(space_dir, relpath), encoding="utf-8") as f:
            text = _scrub(f.read())
        problems += _check_forbidden(relpath, text)
        contents[relpath] = text
    contents["package.template.json"] = _package_template_json(space_dir)
    contents["space.template.json"] = _space_template_json(space_dir)
    for relpath in ("package.template.json", "space.template.json"):
        problems += _check_forbidden(relpath, contents[relpath])
    ported = _ported_from(contents["client/src/App.tsx"])
    if not ported:
        problems.append("client/src/App.tsx: no PORTED_FROM stamp")
    if problems:
        for problem in problems:
            print("PROBLEM: " + problem, file=sys.stderr)
        return 1
    # Replace the template tree wholesale so removed wrapper files
    # do not linger; screenshots/ and README.md live outside space/.
    for relpath in _template_files():
        if relpath not in contents:
            os.remove(os.path.join(SPACE_TEMPLATE_DIR, relpath))
    manifest_files = {}
    for relpath, text in sorted(contents.items()):
        dest = os.path.join(SPACE_TEMPLATE_DIR, relpath)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        manifest_files[relpath] = _sha256(text.encode())
    manifest = {
        "template": "chart-app",
        "version": 1,
        "ported_from_render_sha256": ported,
        "placeholders": PLACEHOLDERS,
        "excluded": {
            "server/src/core/": "verbatim synced copy of chart/core/, "
            "created by scripts/sync-core.sh, never templated",
            "package.json": "platform scaffold owns it; "
            "package.template.json is the dependency reference",
            "space.json": "platform scaffold owns it; "
            "space.template.json is the metadata reference",
            "app.db, blobs, audits, node_modules, dist": "runtime/build state",
        },
        "files": manifest_files,
    }
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print("packaged %d files into chart/app/space/" % len(contents))
    print("PORTED_FROM render() sha256 %s" % ported)
    return 0


def check():
    problems = []
    if not os.path.exists(MANIFEST_PATH):
        print("PROBLEM: chart/app/TEMPLATE.json missing; run package", file=sys.stderr)
        return 1
    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)
    on_disk = _template_files()
    if sorted(manifest["files"]) != on_disk:
        problems.append(
            "manifest file list != chart/app/space/ contents "
            "(manifest-only: %s; disk-only: %s)"
            % (
                sorted(set(manifest["files"]) - set(on_disk)),
                sorted(set(on_disk) - set(manifest["files"])),
            )
        )
    for relpath, expected in sorted(manifest["files"].items()):
        path = os.path.join(SPACE_TEMPLATE_DIR, relpath)
        if not os.path.exists(path):
            continue
        with open(path, "rb") as f:
            data = f.read()
        if _sha256(data) != expected:
            problems.append("%s: sha256 differs from manifest" % relpath)
        problems += _check_forbidden(relpath, data.decode("utf-8"))
    if os.path.exists(os.path.join(SPACE_TEMPLATE_DIR, "server/src/core")):
        problems.append("server/src/core/ must not be templated (sync-core.sh owns it)")
    app_tsx = os.path.join(SPACE_TEMPLATE_DIR, "client/src/App.tsx")
    if os.path.exists(app_tsx):
        with open(app_tsx, encoding="utf-8") as f:
            ported = _ported_from(f.read())
        if ported != manifest["ported_from_render_sha256"]:
            problems.append("App.tsx PORTED_FROM != manifest stamp")
        core_sha = _core_render_sha()
        if ported != core_sha:
            problems.append(
                "App.tsx PORTED_FROM %s != core render() %s; "
                "port/review the render change, then re-package" % (ported, core_sha)
            )
    if problems:
        for problem in problems:
            print("PROBLEM: " + problem, file=sys.stderr)
        return 1
    print(
        "template ok: %d files, PORTED_FROM matches core render() %s"
        % (len(manifest["files"]), manifest["ported_from_render_sha256"])
    )
    return 0


def install(target, tpt_dir, tpt_home, space_dir, name, slug, force):
    target = os.path.abspath(os.path.expanduser(target))
    values = {
        "{{TPT_DIR}}": os.path.abspath(os.path.expanduser(tpt_dir)),
        "{{TPT_HOME}}": os.path.abspath(os.path.expanduser(tpt_home)),
        "{{SPACE_DIR}}": os.path.abspath(os.path.expanduser(space_dir)),
        "{{HOME}}": os.path.expanduser("~"),
        "{{SPACE_NAME}}": name,
        "{{SPACE_SLUG}}": slug,
    }
    written, skipped = [], []
    for relpath in _template_files():
        with open(os.path.join(SPACE_TEMPLATE_DIR, relpath), encoding="utf-8") as f:
            text = f.read()
        for placeholder, value in values.items():
            text = text.replace(placeholder, value)
        dest = os.path.join(target, relpath)
        if os.path.exists(dest) and not force:
            with open(dest, encoding="utf-8") as f:
                if f.read() == text:
                    skipped.append(relpath + " (identical)")
                    continue
            skipped.append(relpath + " (exists, kept; --force overwrites)")
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        written.append(relpath)
    print("installed %d files into %s" % (len(written), target))
    for relpath in skipped:
        print("  skipped: " + relpath)
    print(
        "next: add the package.template.json dependencies through the "
        "platform, run scripts/sync-core.sh, then build/audit the Space "
        "(chart/app/README.md has the full sequence)"
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    pkg = sub.add_parser("package", help="refresh template from a live Space source")
    pkg.add_argument("--space-dir", required=True)
    sub.add_parser("check", help="verify manifest, placeholders, PORTED_FROM")
    inst = sub.add_parser("install", help="materialize template into a Space source")
    inst.add_argument("--target", required=True)
    inst.add_argument("--tpt-dir", default=os.path.join("~", "workspace", "tpt"))
    inst.add_argument("--tpt-home", default=os.path.join("~", "workspace", "tpt_user_files"))
    inst.add_argument("--space-dir", default=None,
                      help="defaults to --target")
    inst.add_argument("--name", default="Chart")
    inst.add_argument("--slug", default="chart")
    inst.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "package":
        return package(args.space_dir)
    if args.command == "check":
        return check()
    return install(
        args.target,
        args.tpt_dir,
        args.tpt_home,
        args.space_dir or args.target,
        args.name,
        args.slug,
        args.force,
    )


if __name__ == "__main__":
    sys.exit(main())
