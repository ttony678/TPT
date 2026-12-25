# Chart app template: recreate the Chart Space from a fresh clone

The reference Chart Space wrapper, packaged (Dec 20 2026) so a
fresh TPT clone recreates the *same* Space: UI shell, panes,
gestures, actions, and sync bridges. Before this, bootstrap told
another Muse to build a wrapper from core docs; the result
rendered the core chart but rebuilt the surrounding chrome
differently and dropped the make-setup pane. The wrapper is code,
so it ships as code.

Core is unchanged and stays the one engine (`chart/core/`,
ADR-0026). This template is only the Space wrapper around it.
`server/src/core/` is deliberately absent: it is the verbatim
synced copy of `chart/core/`, created by `scripts/sync-core.sh`
at install time and `cmp`-checked, never a second source.

## Layout

```text
chart/app/
  README.md          this file: the bootstrap copy sequence
  template.py        package | install | check (stdlib only)
  TEMPLATE.json      manifest: per-file sha256, PORTED_FROM stamp,
                     placeholders, exclusions
  space/             the wrapper source, deployment paths replaced
                     by {{PLACEHOLDERS}} (see TEMPLATE.json)
    client/src/      App.tsx (checked port of core render()) plus
                     gesture/pane helpers and their unit tests
    server/src/      actions.ts, privileged.ts (core host glue),
                     schema.ts (seed/mirror tables only)
                     shapes.ts, chartload.ts (shared with the hosted
                     app, docs/adr/hosted-user-id.md), user.ts
                     (Tony hardcoded; every user-data row has user_id)
    drizzle/         Space DB migrations (seed + setups mirror)
    scripts/         sync-core.sh, tpt_setups_rows.py (bridges)
    package.template.json / space.template.json
                     dependency + metadata reference; the platform
                     scaffold owns the real package.json/space.json
  screenshots/       reference desktop + phone captures of the
                     wrapper this template reproduces
```

## Recreate the Space (fresh clone)

Prerequisites: `BOOTSTRAP.md` steps 1-3 done (clone, `TPT_HOME`
chosen, `execution/bootstrap.py init|doctor` clean). Platform
fact: each Space runs on a separate host/container with its own
filesystem and DB, not the agent VM filesystem. Same absolute
paths are shadow copies; symlinks never reach VM user files.
Files cross only via the explicit hash/conflict-checked bridges
below. Setting the same `TPT_HOME` string in a Space shares
nothing.

1. **Verify the template against this clone's core.**

   ```bash
   python3 chart/app/template.py check
   ```

   Manifest hashes must match and the template's `PORTED_FROM`
   stamp must equal core `render()`'s sha256. A mismatch means
   core moved since packaging: port/review the render change in
   the wrapper first (core-first rule), then re-package.

2. **Create a TypeScript Space** through the Muse builder (name
   and slug are the owner's choice; reference deployment: Chart /
   chart). Keep the scaffold it generates: it owns `package.json`,
   `space.json`, the icon, and the recorded package set.

3. **Install the template into the scaffold source tree.**

   ```bash
   python3 chart/app/template.py install \
     --target <space source dir> --force \
     --tpt-dir ~/workspace/tpt \
     --tpt-home ~/workspace/tpt_user_files \
     --space-dir <space source dir> \
     --name Chart --slug chart
   ```

   `--force` overwrites scaffold placeholder files with the
   wrapper; `package.json`/`space.json` are never written (the
   `*.template.json` copies land beside them as reference).
   Placeholders substituted: `{{TPT_DIR}}` (clone path),
   `{{TPT_HOME}}` (deployment user-files path), `{{SPACE_DIR}}`,
   `{{HOME}}`, `{{SPACE_NAME}}`, `{{SPACE_SLUG}}`. Point them at
   this deployment's real VM paths; they are how the wrapper's
   agent-task bridge strings and host glue name the clone, the
   user files, and itself.

4. **Add the dependencies** in `space/package.template.json`
   through the platform's package tool (never hand-edit
   `package.json` specs): React, TanStack Query, Drizzle, Zod,
   Tailwind come with the scaffold; `lightweight-charts` is the
   one addition (4.2.x API; the reference deployment pins a
   platform-reviewed tarball, `{{PLATFORM_SPEC:...}}` marks those
   specs). Apply `space.template.json`'s description to the
   scaffold's `space.json`, keeping its slug and platform fields.
   Delete the two `*.template.json` files from the Space source
   once applied.

5. **Sync core into the Space.**

   ```bash
   bash <space source dir>/scripts/sync-core.sh
   ```

   Verifies the `PORTED_FROM` stamp against the clone's core,
   copies `analysis_chart.py`, `theme.json`, `chart_store.py`,
   and the vendored library into `server/src/core/`, and
   `cmp`-checks every file. Never edit that copy by hand.

6. **Build and audit the Space**, then compare against
   `screenshots/reference-desktop.png` and
   `screenshots/reference-phone.png`. Same chrome, same panes:
   ticker search with favorites, timeframe row, indicator
   toggles, ray tools with undo/redo, make-setup pane, ellipsis
   Manage pane, phone bottom bar with no horizontal scroll.
   Functional checks: search a ticker, switch timeframe,
   on a phone slide up from the ticker and timeframe buttons
   to switch (`docs/adr/slide-to-pick.md`),
   flip Trends off/on (lazy indicators: trends off by
   default, off computes nothing, on computes just that
   group from cached bars), pan left past the loaded edge
   (older 180-bar chunks prepend without a view jump, up
   to 1980 bars), draw
   and drag both ray types, undo/redo, open make-setup and
   Manage, confirm the live tick updates and pull-to-refresh
   does not fire. Run the wrapper unit tests
   (`client/src/*.test.ts`) with the Space's test runner.

7. **Wire the bridges** (host/VM filesystems are separate):
   - Chart user files: the Space-host store is UI truth; the VM
     `$TPT_HOME/chart` files are the hash-guarded mirror
     (`chart/core/chart_sync.py apply-export | import-payload |
     check`; the Manage pane's sync action asks the agent to run
     it). A conflict overwrites nothing.
   - TPT setups in the Manage pane and automatic chart
     overlay (ADR-0029): the agent runs
     `scripts/tpt_setups_rows.py --trigger <monitor|create|
     edit|close|manual|auto>` on the VM and passes its output
     verbatim (rows + `generated_at`/`source_hash`/`trigger`
     freshness metadata, ADR-0028) to the Space action
     `importTptSetups`, then verifies `listTptSetups` reports
     the same `sourceHash`. This happens automatically: after
     a monitor handoff with `setup_mirror.refresh_needed` and
     after every successful create/edit/close, same turn; the
     pane and chart also label a mirror older than 35
     minutes (or unknown hash/age) STALE and auto-request
     one sync per stale snapshot (deduped server-side); the
     overlay query runs on chart load, not only Manage open.
     Display only, setup files
     stay truth; never edit setup files during sync.
   - A fresh deployment starts with no drawings/setups/prefs;
     that is correct. Seed migration applies per file only while
     absent, which is why bootstrap init creates no chart JSON.

## Update the template

Wrapper changes land in the live Space first (core changes land
in `chart/core/` first, then sync the Space the same turn), then
re-package in the same PR:

```bash
python3 chart/app/template.py package --space-dir <live space source>
python3 chart/app/template.py check
python3 chart/tests/test_app_template.py
```

`package` copies the allowlist, scrubs deployment paths to
placeholders, refuses secret-shaped strings or unscrubbed paths
(this repo is public), and rewrites `TEMPLATE.json`. Refresh the
reference screenshots when the chrome changes. A template that
lags the live Space is the bug this directory exists to prevent:
the next fresh clone would silently get the old UI.
