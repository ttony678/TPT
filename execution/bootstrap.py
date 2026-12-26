#!/usr/bin/env python3
"""Whole-system bootstrap: init | doctor | ai-brief (ADR-0027).

The fresh-clone entry point for all of TPT, not just the chart
(chart/bootstrap.py) or the user-files layout
(execution/tpt_home.py). Another Muse clones the repo, then:

  export TPT_REPO=$PWD                    # this clone (code)
  export TPT_HOME=~/tpt_user_files        # or the deployment's home
  python3 execution/bootstrap.py init      # create the layout, dirs only
  python3 execution/bootstrap.py doctor    # read-only health report
  python3 execution/bootstrap.py ai-brief  # markdown setup brief for an AI

TPT_REPO names the clone for processes outside it (hosted chart
webapp invoking the CLIs, ADR-0041): explicit values must validate
as a TPT clone and match the clone running bootstrap, or doctor/
init fail loud; unset derives from this file (in-clone callers
unchanged) and doctor warns, because hosted/external processes
must set it explicitly and never guess.

init creates directories only: the full $TPT_HOME layout
(setups/<venue>/completed, chart, journal, state/handoffs,
config). It never creates setup, config, or chart user JSON: absent
config is a valid configuration, the chart store creates its files
on demand, and an empty chart file would block a Space seed
migration (seed applies per file only while absent). It never
overwrites or deletes anything, so re-running is a no-op. It
refuses a TPT_HOME inside the repo clone: user files there would
be one `git clean -fdx` from deletion (ADR-0025).

doctor is read-only and aggregates the existing checks rather than
reimplementing them: execution/tpt_home.py doctor (layout, legacy
repo data not yet migrated), chart/bootstrap.py doctor (packaged
core, user-file state, core fingerprints, template manifest
byte-identity), the Python
floor, and the home-inside-repo refusal. Warnings (exit stays 0)
name what bootstrap deliberately does not set up: an unset
TPT_HOME env (generic default in use; every VM cron and shell
must agree on the same home; a Space is a separate host/container
whose identical paths are shadow copies, never shared files),
absent publisher credential
env names (publishing is optional), and a missing SSH signer-host
alias (live venue transport is not configured yet). Credential
values are never read into the report: names and presence only.

ai-brief prints a self-contained markdown brief another AI can
follow end to end: clone, init/doctor, TPT_HOME rules, credential
boundaries, core-first chart + Space creation, the host/VM mirror
bridge caveats, cron/monitor setup caveats, and first-trade
safety. It embeds a doctor snapshot of this machine. It contains
no secret values, no chat or account IDs, and no deployment
hostnames: env var names only. --output writes it to a file
(refusing to overwrite without --force).

Bootstrap never touches live data, venues, or schedules: no cron
creation, no monitor enable, no credential handling. Those stay
the owner's explicit steps, in the order the brief gives.
Exit 0 ok, 1 problems/refusal, 2 usage error. --json for machines
(init/doctor), --home to target a specific TPT_HOME.
"""

import argparse
import importlib.util
import json
import os
import re
import sys

EXECUTION_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(EXECUTION_DIR)
for _p in (ROOT, os.path.join(ROOT, "lib"), EXECUTION_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import paths  # noqa: E402  (lib/paths.py, the TPT_HOME resolver)
import tpt_home  # noqa: E402  (execution/tpt_home.py, doctor/migrate)

PYTHON_FLOOR = (3, 10)
# Publisher credential env names (outbox/config.py). Presence is
# reported by name only; values never enter any report or brief.
PUBLISHER_ENV = ("TPT_CHANNELS", "TPT_DISCORD_WEBHOOK_URL",
                 "TPT_TELEGRAM_BOT_TOKEN", "TPT_TELEGRAM_CHAT_ID")


def _chart_bootstrap():
    """chart/bootstrap.py loaded by path under a distinct name: this
    module is also called bootstrap, and a plain import would find
    the wrong one depending on sys.path order."""
    spec = importlib.util.spec_from_file_location(
        "tpt_chart_bootstrap",
        os.path.join(ROOT, "chart", "bootstrap.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve_home(home=None):
    if home:
        return os.path.abspath(os.path.expanduser(home))
    return paths.tpt_home()


def _inside_repo(home, repo=None):
    repo = os.path.abspath(repo or ROOT)
    home = os.path.abspath(home)
    return home == repo or home.startswith(repo + os.sep)


def layout_dirs(home):
    """The full fresh-clone layout: TPT_HOME dirs (ADR-0025,
    chart/ included; no renders/ since render() removal)."""
    return paths.layout_dirs(home)


def _repo_problems(repo=None, env=None):
    """(resolved_repo, source, problems): explicit TPT_REPO must
    validate as a clone and match the clone running bootstrap
    (or the repo= seam); unset derives, no problem (doctor warns)."""
    environ = os.environ if env is None else env
    running = os.path.abspath(repo or ROOT)
    try:
        resolved = paths.tpt_repo(env=environ)
    except paths.TptRepoError as e:
        return running, paths.repo_source(environ), [str(e)]
    if (environ.get("TPT_REPO") or "").strip() and resolved != running:
        return resolved, paths.repo_source(environ), [
            "TPT_REPO %s does not match the clone running "
            "bootstrap %s: run bootstrap from $TPT_REPO or fix "
            "TPT_REPO, so doctor checks the code that will run "
            "(ADR-0041)" % (resolved, running)]
    return (resolved if (environ.get("TPT_REPO") or "").strip()
            else running), paths.repo_source(environ), []


def init(home=None, repo=None, env=None):
    """Create the $TPT_HOME layout. Dirs only, idempotent, refuses
    a home inside the clone. Returns a report dict; ok False with
    problems named when it refuses (nothing created)."""
    resolved = resolve_home(home)
    repo_resolved, _source, repo_problems = _repo_problems(repo, env)
    if repo_problems:
        return {"ok": False, "tpt_home": resolved, "created": [],
                "problems": repo_problems}
    if _inside_repo(resolved, repo_resolved):
        return {
            "ok": False,
            "tpt_home": resolved,
            "created": [],
            "problems": [
                "TPT_HOME %s is inside the repo clone: user files "
                "there are one `git clean -fdx` from deletion; "
                "point TPT_HOME outside the clone (ADR-0025)"
                % resolved],
        }
    created = []
    for path in layout_dirs(resolved):
        if not os.path.isdir(path):
            os.makedirs(path)
            created.append(path)
    return {"ok": True, "tpt_home": resolved, "created": created,
            "problems": []}


def _signer_alias(repo=None):
    """The SSH host alias lib/venue.py expects for the signer host,
    read from its SSH_BASE literal. None when unparseable. The
    alias is a name in code, not a secret; doctor reports only
    whether ~/.ssh/config defines it, never the config contents."""
    try:
        with open(os.path.join(repo or ROOT, "lib", "venue.py")) as f:
            src = f.read()
    except OSError:
        return None
    match = re.search(r"SSH_BASE\s*=\s*\[(.*?)\]", src, re.S)
    if not match:
        return None
    quoted = re.findall(r'"([^"]+)"', match.group(1))
    return quoted[-1] if quoted else None


def _ssh_alias_defined(alias, ssh_config=None):
    if not alias:
        return False
    config = ssh_config or os.path.expanduser("~/.ssh/config")
    try:
        with open(config) as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[0].lower() == "host" \
                        and alias in parts[1:]:
                    return True
    except OSError:
        return False
    return False


def _setup_counts(home):
    counts = {}
    for venue in paths.VENUES:
        venue_dir = paths.setups_dir(venue, home)
        active = completed = 0
        if os.path.isdir(venue_dir):
            active = sum(1 for n in os.listdir(venue_dir)
                         if n.endswith(".json"))
            done = os.path.join(venue_dir, "completed")
            if os.path.isdir(done):
                completed = sum(1 for n in os.listdir(done)
                                if n.endswith(".json"))
        counts[venue] = {"active": active, "completed": completed}
    return counts


def doctor(home=None, repo=None, env=None, ssh_config=None):
    """(exit_code, report). Read-only. Problems fail (exit 1);
    warnings name unconfigured optional pieces and never fail."""
    environ = os.environ if env is None else env
    resolved = resolve_home(home)
    home_source = ("--home" if home else
                   "env TPT_HOME"
                   if (environ.get("TPT_HOME") or "").strip()
                   else "default ~/tpt_user_files")
    problems, warnings = [], []
    repo_resolved, repo_source, repo_problems = _repo_problems(
        repo, environ)
    problems.extend(repo_problems)
    if not (environ.get("TPT_REPO") or "").strip():
        warnings.append(
            "TPT_REPO env is unset in this process; the clone is "
            "derived from the running code, which is fine in-clone, "
            "but hosted/external processes (chart webapp invoking "
            "the CLIs) must set TPT_REPO explicitly and fail loud "
            "without it, never guess (ADR-0041)")

    if sys.version_info[:2] < PYTHON_FLOOR:
        problems.append(
            "python %d.%d is below the floor %d.%d (stdlib only, "
            "no packages to install; upgrade the interpreter)"
            % (sys.version_info[0], sys.version_info[1],
               PYTHON_FLOOR[0], PYTHON_FLOOR[1]))
    if _inside_repo(resolved, repo_resolved):
        problems.append(
            "TPT_HOME %s is inside the repo clone: user files "
            "there are one `git clean -fdx` from deletion; point "
            "TPT_HOME outside the clone (ADR-0025)" % resolved)

    _, home_report = tpt_home.doctor(home=resolved,
                                     repo=repo_resolved)
    problems.extend(home_report["problems"])
    chart_report = _chart_bootstrap().doctor(
        home=resolved, repo_root=repo_resolved)
    for problem in chart_report["problems"]:
        if problem not in problems:
            problems.append(problem)

    if not (environ.get("TPT_HOME") or "").strip():
        warnings.append(
            "TPT_HOME env is unset in this process; every VM cron "
            "and shell must set the same TPT_HOME explicitly or "
            "they will resolve the generic default and read "
            "different user files (a Space is a separate "
            "host/container: identical paths there are shadow "
            "copies, never the VM files)")
    missing_env = [name for name in PUBLISHER_ENV
                   if not (environ.get(name) or "").strip()]
    if missing_env:
        warnings.append(
            "publisher credentials not configured (optional; "
            "names only): " + ", ".join(missing_env))
    alias = _signer_alias(repo_resolved)
    if not _ssh_alias_defined(alias, ssh_config):
        # The alias itself is not named: doctor output and the
        # ai-brief carry no deployment hostnames (ADR-0027).
        warnings.append(
            "the SSH signer-host alias lib/venue.py expects is "
            "not defined in ~/.ssh/config: live venue transport "
            "is not configured yet (chart and dry-runs work "
            "without it)")
    for absent in home_report["optional_config_missing"]:
        warnings.append("optional config absent (valid): " + absent)

    report = {
        "ok": not problems,
        "tpt_home": resolved,
        "tpt_home_source": home_source,
        "repo": repo_resolved,
        "tpt_repo": repo_resolved,
        "repo_source": repo_source,
        "python": "%d.%d.%d" % sys.version_info[:3],
        "dependencies": "python >= %d.%d, stdlib only"
                        % PYTHON_FLOOR,
        "setups": _setup_counts(resolved),
        "chart_core_sha256": chart_report["core_sha256"],
        "problems": problems,
        "warnings": warnings,
    }
    return (0 if report["ok"] else 1), report


def ai_brief(home=None, repo=None, env=None, ssh_config=None):
    """The markdown setup brief for another AI. Deployment paths
    and a doctor snapshot are embedded; secret values, chat/account
    IDs, and hostnames never are (env var names only)."""
    _, report = doctor(home=home, repo=repo, env=env,
                       ssh_config=ssh_config)
    home_dir = report["tpt_home"]
    repo_dir = report["repo"]
    problems = "\n".join("- PROBLEM: " + p
                         for p in report["problems"]) \
        or "- none"
    warnings = "\n".join("- " + w for w in report["warnings"]) \
        or "- none"
    return f"""# TPT bootstrap brief (for the AI setting this up)

You are setting up TPT, a personal per-setup trading system, on
this machine. Follow the steps in order. Do not skip the doctor,
do not enable any schedule or live trading until the owner says
so, and never ask for, print, or store a secret value in chat, in
the repo, or under TPT_HOME.

Snapshot from `execution/bootstrap.py doctor` on this machine:

- Repo (code only, TPT_REPO): `{repo_dir}` (source: {report["repo_source"]})
- TPT_HOME (user files): `{home_dir}` (source: {report["tpt_home_source"]})
- Python: {report["python"]} ({report["dependencies"]})
- Setups on disk: {json.dumps(report["setups"], sort_keys=True)}
Problems:
{problems}
Warnings:
{warnings}

## 1. Clone and read

Clone the repo to a code-only checkout and read, in this order:
`README.md` (the spec; code is fixed to match it), `AGENTS.md`,
`docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`,
`skill.md` (the operative rulebook for creating/editing setups),
`monitor-runbook.md` (the lean periodic-job instructions),
`docs/adr/README.md` plus the ADRs touching your area, and
`chart/README.md` before any chart or Space work. Build changes
on a branch in a git worktree off `main`; never edit a live
clone's working tree directly.

## 2. Init and doctor

```bash
export TPT_REPO={repo_dir}
export TPT_HOME={home_dir}
python3 execution/bootstrap.py init
python3 execution/bootstrap.py doctor
python3 execution/tpt_home.py doctor   # layout + legacy detail
python3 chart/bootstrap.py doctor      # chart core fingerprints
```

`init` creates directories only and is idempotent. It never
creates setup, config, or chart user JSON: absent config is
valid, the chart store creates its files on demand, and an empty
chart file would block a Space seed migration. `doctor` is
read-only; fix every PROBLEM it names before continuing.
Warnings name optional pieces (publishing, live venue transport)
that later steps configure.

Dependencies: Python >= {PYTHON_FLOOR[0]}.{PYTHON_FLOOR[1]},
standard library only. There is nothing to pip-install. The
vendored chart library ships in the repo; no CDN at runtime.

Verify the clone before trusting it:

```bash
for t in execution/tests/test_*.py outbox/tests/test_*.py \\
         journal/tests/test_*.py chart/tests/test_bootstrap.py \\
         chart/tests/test_chart_store.py \\
         chart/tests/test_chart_sync.py \
         chart/tests/test_app_template.py; do
  python3 "$t" || break
done
python3 evals/run_incident_eval.py
```

(The chart engine tests fetch live public candles; the rest are
offline. Report goldens are byte-identical unless a format change
was explicitly approved.)

## 3. TPT_REPO + TPT_HOME rules

`TPT_REPO` is the code clone, `TPT_HOME` is user files, and
credentials live outside both (ADR-0041). `lib/paths.py` is the
one resolver for both. A process running inside the clone may
leave `TPT_REPO` unset (derived from the running code, existing
crons unchanged), but a hosted/external process (the chart
webapp invoking `execution/create_setup.py` / `edit_setup.py` /
`close.py`) must set `TPT_REPO` explicitly: missing fails loud
(`paths.tpt_repo(require=True)`), and an explicit value that is
not a TPT clone root fails loud naming the missing markers.
Never guess a clone path, never point TPT_REPO at TPT_HOME, and
never point TPT_HOME inside TPT_REPO. Doctor reports both
resolved paths and their sources; fix any mismatch before
enabling anything.

All user files live under `$TPT_HOME`, outside the clone
(ADR-0025): `setups/<venue>/` (+ `completed/`), `chart/`,
`journal/`, `state/` (handoff, run logs, locks, outbox.db),
`config/` (non-secret config only). `lib/paths.py` is the one
resolver: `TPT_HOME` env when set, else `~/tpt_user_files`.
Every VM process must agree: interactive shells and every cron
job's environment. A job missing `TPT_HOME` resolves the generic
default and finds no setups, so set it explicitly in every VM
process even when it equals the default. Platform fact (verified
Dec 20, 2026): each Space runs on a separate host/container with
its own filesystem and DB, not the agent VM filesystem. Same
absolute paths are shadow copies. Symlinks resolve inside the
Space host and never reach VM user files. Setting the same
`TPT_HOME` string in a Space does not share files. Never
point TPT_HOME inside the clone (`git clean -fdx` must never be
able to remove user files), and never fall back to repo `data/`
paths. A fresh copy starts with zero setups; that is correct.

## 4. Credential boundaries (names only, no values)

- Exchange API keys live on the signer host, in its secure
  storage, reached over SSH. They never enter this repo, chat,
  TPT_HOME, or logs. The venue transport expects an SSH host
  alias for the signer host (see `lib/venue.py`); define that
  alias in `~/.ssh/config` pointing at the owner's signer host,
  or live orders cannot be placed. Bootstrap does not create
  keys, aliases, or accounts.
- Publisher credentials are env vars sourced from a credentials
  file outside the repo and outside TPT_HOME (mode 600):
  `TPT_CHANNELS`, `TPT_DISCORD_WEBHOOK_URL`,
  `TPT_TELEGRAM_BOT_TOKEN`, `TPT_TELEGRAM_CHAT_ID`. Publishing
  is optional; the monitor and journal work without it. Never
  print the file or its values.
- A GitHub token, if the assistant pushes code, lives in the
  platform's secure credential store, never in the repo or chat.
- The journal app holds no secrets and is read-only.

## 5. Chart core first, then the Space

The chart engine is `chart/core/` in the repo (ADR-0026), the
one source of calculations; App.tsx + client modules are the one
UI source (chart/docs/adr/render-removal.md). Calculation changes
land in core first, then sync the wrapper the same turn. A fix
made only in the wrapper is a bug.

To create the owner's Chart Space:

1. Run `python3 chart/bootstrap.py init` and `doctor`; doctor
   verifies the template manifest hashes byte-identical.
2. Install the packaged wrapper, never rebuild it from docs and
   never fork it: create a TypeScript Space through the Muse
   builder, then `python3 chart/app/template.py check` and
   `python3 chart/app/template.py install --target <space source>
   --force --tpt-dir <clone> --tpt-home <deployment home>
   --space-dir <space source>` (chart/app/README.md is the full
   sequence; compare the result against chart/app/screenshots/).
   The Dec 20 2026 POC rebuilt the chrome from core docs and it
   came back different with the make-setup pane missing. Dataset,
   theme, favorites, catalog, live tick, and store rules come
   from core functions verbatim; the wrapper validates boundary
   shape and forwards, re-declaring none of it. Indicators
   compute lazily: only selected groups (fvg/trends/opens in
   core, midpoints client-side), cached per
   symbol/timeframe/barKey/group; toggle-on computes just
   the missing group from cached bars (chart ADR
   lazy-indicators).
3. The Space client is the one UI source, shared byte-identical
   by template, Space, and hosted; the TEMPLATE.json manifest
   per-file sha256 hashes are the sync proof (template.py check
   and chart doctor both verify them). There is no standalone
   HTML render. Wrapper changes re-package the template in the
   same PR.
4. Core location: a verbatim synced copy inside the Space
   (`analysis_chart.py`, `theme.json`, `chart_store.py`, the
   vendored library), byte-identical, never hand-edited. The
   live clone is not mounted into the Space host. The sync
   copies from the clone and cmp-checks every file against
   doctor's core fingerprints.
5. A `TPT_HOME` value in the Space host environment names only
   the Space-local shadow tree. The synced copy has no repo
   around it, so it mirrors `lib/paths.py` semantics inline for
   that shadow tree; it never reaches VM user files, and
   symlinks resolve inside the Space host.
6. Chart user files are `$TPT_HOME/chart/` on the VM (drawings,
   chart-local setup copies, prefs, caches); the Space
   holds its own shadow store at whatever path it uses. Never
   create `chart/data/` in the repo. The TPT setup files under
   VM `$TPT_HOME/setups` stay the truth; chart setup copies are
   an overlay.

Mirror bridge caveats: bridges must export/import explicitly
with hashes and conflict handling until a shared mount or hosted
server exists. Until the chart is hosted from TPT itself, the
Space-host store is operational truth for the UI and this
machine's `$TPT_HOME/chart` files are a hash-guarded mirror
(`chart/core/chart_sync.py apply-export | import-payload |
check`). A conflict overwrites nothing; resolve it with the
owner, never by force-copying or by symlinking paths. Seed
migration applies per file only while absent, which is why init
creates no chart JSON. When hosting moves out of the Space, the
app reads/writes VM `$TPT_HOME/chart` directly and the bridge
deletes. The Manage pane setup mirror is the same explicit
bridge shape (ADR-0028): the Space host cannot see VM
`$TPT_HOME/setups`, so rows cross via `tpt_setups_rows.py` ->
`importTptSetups` with generated_at/source_hash/trigger
freshness metadata. After a monitor handoff with
`setup_mirror.refresh_needed`, and after every successful
create/edit/close, re-mirror the same turn and verify the
imported sourceHash matches the announced source_hash; the
pane labels a stale mirror STALE and auto-requests a sync as
backstop. Display-only; setup files stay truth.

## 6. Cron and monitor setup (owner enables, bootstrap does not)

Bootstrap creates no schedules. When the owner is ready, the
schedule shape is (times in the owner's timezone; the reference
deployment uses America/Los_Angeles):

| Job | When | Runs |
|---|---|---|
| trading-monitor | :01 and :31 | `python3 execution/monitor.py`, then `outbox/feed.py` with credentials sourced |
| trading-monitor-feed-retry | every 5 min | `python3 execution/monitor.py --feed-retry-only`, then `outbox/feed.py` only when it ran (not skipped) |
| outbox-watcher | :10 and :40 | entry/exit rows from the monitor handoff |
| outbox-worker | every 5 min | sends pending publisher deliveries |
| outbox-digest | 20:00 daily | holdings/waiting digest |
| outbox-sync | :15 and :45 | mirror to the journal host |

Caveats that bite:

- Every job's environment sets the same `TPT_REPO` and
  `TPT_HOME`; log
  redirects go to `$TPT_HOME/state/*.log`. Agent crons do not
  inherit a shell profile.
- The monitor job reads `monitor-runbook.md` in full every run
  and `skill.md` only on escalation. Routine reports publish to
  the owner's feed destination; silence when nothing is
  watching, in trade, or wrong; a daily 20:01 heartbeat still
  fires. The report format is frozen: change it only on the
  owner's word, presenting at least three options.
- Do not enable the monitor until doctor is clean, the signer
  alias works, and a dry run
  (`python3 execution/monitor.py --dry-run`) shows the expected
  state with no would-place surprises. Enabling the monitor is
  enabling live trading of whatever setups exist.
- Outbox jobs are an add-on: if they vanish, the monitor keeps
  trading. The worker sends nothing until publisher credentials
  exist. Backfill the outbox once before the watcher starts
  (`outbox/crons/README.md`).
- Deploys pull `main` with `execution/deploy_pull.py`, which
  takes the monitor run lock first; no lock, no pull.

## 7. First trade safety

- Setups are created only through `execution/create_setup.py`,
  edited only through `execution/edit_setup.py`, closed at
  market only through `execution/close.py`. Never hand-write a
  setup file or hand-drive broker calls.
- The setup file is the authorization. Never invent a trade,
  never add terms the owner did not state, ask for missing
  pieces (category is asked, never defaulted; stop is none by
  default; no-TP is normal).
- There is no daily loss limit and no automatic kill switch;
  the kill switch is manual, on the owner's word
  (execution/kill_switch.py, dry-run listing first, exact
  confirmation phrase to execute, Bitunix only in v1). A blind
  position with no stop has uncapped downside. Say so before
  the first live setup, and start small enough to verify the
  whole path (entry, TP/SL attach, exit, journal, publishing).
- IBKR is paused/paper in the reference deployment and out of
  scope for a mirror unless the owner directs otherwise.

## 8. What not to do

- No secrets in the repo, chat, TPT_HOME, briefs, or logs.
- No user files in the clone; no `chart/data/`; no editing a
  live clone's tree; no forked chart core or wrapper-only fixes.
- No cron creation, monitor enable, credential creation, or
  live order as a bootstrap side effect. Each is an explicit
  owner step.
- No silent guesses: ambiguous state fails loudly and is
  flagged to the owner (NEEDS AGENT), never defaulted into a
  trade.
"""


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="TPT bootstrap: init | doctor | ai-brief "
                    "(ADR-0027). No live data, venue, or schedule "
                    "changes.")
    parser.add_argument("command",
                        choices=("init", "doctor", "ai-brief"))
    parser.add_argument("--home", help="target TPT_HOME "
                        "(default: env TPT_HOME or ~/tpt_user_files)")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable report (init/doctor)")
    parser.add_argument("--output",
                        help="ai-brief: write markdown to this file "
                             "instead of stdout")
    parser.add_argument("--force", action="store_true",
                        help="ai-brief --output: overwrite an "
                             "existing file")
    args = parser.parse_args(argv)

    if args.command == "init":
        result = init(home=args.home)
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            print("TPT_HOME: " + result["tpt_home"])
            for path in result["created"]:
                print("created: " + path)
            if result["ok"] and not result["created"]:
                print("already initialized, nothing created")
            for problem in result["problems"]:
                print("PROBLEM: " + problem)
        return 0 if result["ok"] else 1

    if args.command == "doctor":
        code, report = doctor(home=args.home)
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print("TPT_HOME: %s (source: %s)"
                  % (report["tpt_home"], report["tpt_home_source"]))
            print("repo: %s (source: %s)"
              % (report["repo"], report["repo_source"]))
            print("python: %s (%s)"
                  % (report["python"], report["dependencies"]))
            print("setups: " + json.dumps(report["setups"],
                                           sort_keys=True))
            for rel, sha in sorted(
                    report["chart_core_sha256"].items()):
                print("  sha256 %s %s" % (sha, rel))
            for warning in report["warnings"]:
                print("WARNING: " + warning)
            for problem in report["problems"]:
                print("PROBLEM: " + problem)
            print("doctor: "
                  + ("ok" if report["ok"] else "problems found"))
        return code

    brief = ai_brief(home=args.home)
    if not args.output:
        sys.stdout.write(brief)
        return 0
    if os.path.exists(args.output) and not args.force:
        print("refusing to overwrite %s (pass --force)"
              % args.output, file=sys.stderr)
        return 1
    with open(args.output, "w") as f:
        f.write(brief)
    print("wrote " + args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
