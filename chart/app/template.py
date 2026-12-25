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

    # Verify manifest hashes (byte-identity) and placeholders
    python3 chart/app/template.py check

package copies an allowlist of wrapper files, replaces
deployment-specific paths with {{PLACEHOLDERS}}, and writes
TEMPLATE.json (per-file sha256 manifest, placeholders).
The manifest hashes are the sync proof: template == Space ==
hosted, byte-identical (chart/docs/adr/render-removal.md).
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
    "server/src/shapes.test.ts",
    "server/src/chartload.ts",
    "server/src/chartload.test.ts",
    "server/src/user.ts",
    "server/src/userid.test.ts",
    "server/src/watchlist.ts",
    "server/src/watchlist.test.ts",
    "server/src/storage.ts",
    "server/src/storage.test.ts",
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
    # Absolute spellings of the same paths (install substitutes
    # placeholders with absolute paths, so the live tree carries
    # these; without them package rewrote {{TPT_HOME}} to
    # {{HOME}}/workspace/... and drifted from the template).
    ("/home/hatch/workspace/ts-spaces/chart", "{{SPACE_DIR}}"),
    ("/home/hatch/workspace/tpt_user_files", "{{TPT_HOME}}"),
    ("/home/hatch/workspace/tpt", "{{TPT_DIR}}"),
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


def _scrub(text):
    for old, new in SCRUB:
        text = text.replace(old, new)
    # The installing machine's own home (CI runner, another VM)
    # scrubs to {{HOME}} too; SCRUB only names the agent VM's.
    home = os.path.expanduser("~")
    if home and home != "/home/hatch":
        text = text.replace(home + "/workspace/tpt_user_files", "{{TPT_HOME}}")
        text = text.replace(home + "/workspace/tpt", "{{TPT_DIR}}")
        text = text.replace(home, "{{HOME}}")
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

def _known_subdirs():
    """Subdirectory names inside ALLOWLIST_DIRS that are parents of ALLOWLIST_EXTRA entries."""
    known = set()
    for extra in ALLOWLIST_EXTRA:
        parts = extra.split("/")
        for subdir, _ in ALLOWLIST_DIRS:
            sp = subdir.split("/")
            if parts[:len(sp)] == sp and len(parts) > len(sp) + 1:
                known.add(os.path.join(subdir, parts[len(sp)]))
    return known


def _collect_dir_entries(space_dir):
    """Collect allowlisted-suffix files from ALLOWLIST_DIRS, refusing unexpected folders."""
    relpaths = []
    problems = []
    known = _known_subdirs()
    for subdir, suffixes in ALLOWLIST_DIRS:
        dirpath = os.path.join(space_dir, subdir)
        if not os.path.isdir(dirpath):
            continue
        for name in sorted(os.listdir(dirpath)):
            full = os.path.join(dirpath, name)
            if os.path.isdir(full):
                reldir = os.path.join(subdir, name)
                if reldir not in known:
                    problems.append(
                        "%s/%s is a directory; only files allowed" % (subdir, name)
                    )
            elif name.endswith(suffixes):
                relpaths.append(os.path.join(subdir, name))
    return relpaths, problems


def package(space_dir):
    space_dir = os.path.abspath(os.path.expanduser(space_dir))
    relpaths = list(ALLOWLIST_FILES) + list(ALLOWLIST_EXTRA)
    dir_entries, dir_problems = _collect_dir_entries(space_dir)
    if dir_problems:
        for problem in dir_problems:
            print("PROBLEM: " + problem, file=sys.stderr)
        return 1
    relpaths += dir_entries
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
    if problems:
        for problem in problems:
            print("PROBLEM: " + problem, file=sys.stderr)
        return 1
    # Replace the template tree wholesale so removed wrapper files
    # do not linger; screenshots/ and README.md live outside space/.
    for relpath in _template_files():
        dest = os.path.join(SPACE_TEMPLATE_DIR, relpath)
        if relpath not in contents and os.path.isfile(dest):
            os.remove(dest)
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
    if problems:
        for problem in problems:
            print("PROBLEM: " + problem, file=sys.stderr)
        return 1
    print(
        "template ok: %d files, manifest hashes byte-identical"
        % len(manifest["files"])
    )
    return 0

def check_live(space_dir):
    """Compare a live Space against the template. Returns 0 if clean, 1 if differences."""
    space_dir = os.path.abspath(os.path.expanduser(space_dir))
    if not os.path.exists(MANIFEST_PATH):
        print("PROBLEM: chart/app/TEMPLATE.json missing; run package", file=sys.stderr)
        return 1
    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)
    differences = []
    template_relpaths = set(manifest["files"])
    # Collect what package() would collect from the live tree.
    live_relpaths = list(ALLOWLIST_FILES) + list(ALLOWLIST_EXTRA)
    known = _known_subdirs()
    for subdir, suffixes in ALLOWLIST_DIRS:
        dirpath = os.path.join(space_dir, subdir)
        if not os.path.isdir(dirpath):
            continue
        for name in sorted(os.listdir(dirpath)):
            full = os.path.join(dirpath, name)
            if os.path.isdir(full):
                reldir = os.path.join(subdir, name)
                if reldir not in known:
                    differences.append("%s/%s: directory inside allowlisted dir" % (subdir, name))
            elif name.endswith(suffixes):
                live_relpaths.append(os.path.join(subdir, name))
    # Compare each template file against scrubbed live file.
    for relpath in sorted(template_relpaths):
        if relpath in ("package.template.json", "space.template.json"):
            continue  # handled below
        live_path = os.path.join(space_dir, relpath)
        if not os.path.exists(live_path):
            differences.append("%s: missing in live Space" % relpath)
            continue
        template_path = os.path.join(SPACE_TEMPLATE_DIR, relpath)
        with open(template_path, "rb") as f:
            template_data = f.read()
        with open(live_path, encoding="utf-8") as f:
            live_text = _scrub(f.read())
        if live_text.encode() != template_data:
            differences.append("%s: content differs" % relpath)
    # package.template.json / space.template.json: compare generated versions.
    for gen_name, src_name, gen_func in (
        ("package.template.json", "package.json", _package_template_json),
        ("space.template.json", "space.json", _space_template_json),
    ):
        src_path = os.path.join(space_dir, src_name)
        if not os.path.exists(src_path):
            differences.append("%s: missing in live Space (needed for %s)" % (src_name, gen_name))
            continue
        template_path = os.path.join(SPACE_TEMPLATE_DIR, gen_name)
        with open(template_path, "rb") as f:
            template_data = f.read()
        generated = gen_func(space_dir)
        if generated.encode() != template_data:
            differences.append("%s: content differs" % gen_name)
    # Extra files: in live allowlisted dirs but not in template.
    for relpath in sorted(live_relpaths):
        if relpath not in template_relpaths and relpath not in ALLOWLIST_FILES and relpath not in ALLOWLIST_EXTRA:
            differences.append("%s: extra file in live Space (not in template)" % relpath)
    if differences:
        for d in differences:
            print(d)
        return 1
    print("live Space clean: matches template")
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
    chk = sub.add_parser("check", help="verify manifest byte-identity and placeholders")
    chk.add_argument("--live", metavar="PATH", default=None,
                     help="compare a live Space dir against the template")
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
        if args.live:
            return check_live(args.live)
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
