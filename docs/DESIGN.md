# Design

The map: what each subsystem is, how they fit, and the
invariants a change must not break. Product principles live in
[PRODUCT.md](PRODUCT.md), the threat model in
[SECURITY.md](SECURITY.md), behavior in the
[README](../README.md), assistant rules in
[skill.md](../skill.md), and the *why* behind each load-bearing
choice in the [ADRs](adr/README.md) and
[chart ADRs](../chart/docs/adr/). This file links those records
instead of copying their reasoning; if a line here would make
future-us ask "why is it like this?", the answer is one link
away.

One file with subsystem sections, deliberately: TPT is several
projects in one repo, but the boundaries between them are the
design, and one map keeps the boundaries visible. A subsystem
earns its own DESIGN.md only when its section outgrows this
file.

## The shape

```text
chat words -> setup file -> deterministic monitor -> venue
                  |                |
                  |                +-> report / handoff -> outbox
                  |                                      |
                  +-> chart overlay/mirror        journal (read-only)
chart core + one client -> Space wrapper / hosted chart
```

Three layers, one boundary: the setup file. The assistant
turns words into files, deterministic code executes files, the
journal only reads copies of what already happened. Publishing
and journal are an add-on on the trading core, never part of
it; either can vanish and trading continues exactly as written
([ADR-0006](adr/0006-journal-readonly-outbox-addon.md)).

## Trading engine

Setup files under `$TPT_HOME/setups/<venue>/` are the contract
and the pre-authorization for a trade; finished setups move to
`completed/` and are never deleted. Checkers answer one
question per setup (did the trigger or exit fire on a closed
bar?) and hold no state beyond watermarks. The monitor runs on
a 30-minute cron, evaluates candle closes, places and
reconciles orders, and writes the frozen report plus a machine
handoff. Signed and order traffic goes through signer pipes on
a separate host; public market data is fetched directly from
the agent machine.

Invariants future-us will be tempted to undo:

- Mutations of shared runtime or venue state go through a CLI
  that locks, validates, executes, and reports; every mutator
  holds the monitor run lock, and no CLI shells out to another
  CLI (shared `lib/` code in-process is the door)
  ([ADR-0011](adr/0011-agent-boundary-cli-mutations.md)).
- Placement writes intent ahead and queries by `clientId`
  before any re-place; the venue does not deduplicate, so
  query-before-retry adoption is the only guard. IBKR has no
  equivalent and fails stop
  ([ADR-0016](adr/0016-placement-idempotency-clientid-intent.md)).
- An invalid setup fails closed and no field is defaulted into
  a trade.
- Reconciliation serves trading; the outbox serves publishing
  only ([ADR-0010](adr/0010-reconciliation-outbox-write-ahead-intent.md)).
- One order-submit path, one lost-order settlement, exit
  coverage by role, and the first partial fill is the whole
  trade ([ADR-0034](adr/0034-one-order-submit-path.md),
  [ADR-0039](adr/0039-one-lost-order-settlement.md),
  [ADR-0033](adr/0033-exit-coverage-by-role.md),
  [ADR-0038](adr/0038-first-partial-fill-is-the-whole-trade.md)).
- Bars are named by role, never by list position; freshness
  and past-target are judged from the newest closed bar and a
  fresh price, and watermarks are monotonic
  ([ADR-0031](adr/0031-candle-contract.md)).
- Above-1h close triggers are Bitunix-only; crypto triggers
  and exits evaluate on spot closes, except a setup declaring
  `bar_source: "perp"` for a symbol with no spot market
  (XAGUSDT)
  ([ADR-0005](adr/0005-above-1h-triggers-bitunix-only.md)).
- A blind feed evaluates no bars, is reported every run, and
  retries until the next poll; entries never catch up after a
  blind window, exits walk every missed bar
  ([ADR-0036](adr/0036-feed-down-error-and-retry.md)).
- Nothing archives while an order or position of ours is open
  or resting
  ([ADR-0037](adr/0037-no-archive-while-ours-open-or-resting.md)).
- Whole-trade tests run the real code against a fake venue;
  production bugs add an incident eval
  ([ADR-0035](adr/0035-end-to-end-fake-venue.md),
  [ADR-0021](adr/0021-incident-revert-eval.md)).

## Chart

`chart/core/` is the one calculation source; App.tsx plus its
client modules are the one UI source, shared byte-identical by
the template, the Space wrapper, and the hosted chart. There
is no standalone HTML client
([render removal](../chart/docs/adr/render-removal.md)). The
Space is a lightweight wrapper that syncs core verbatim and
never forks
([space wraps core](../chart/docs/adr/space-wraps-core.md));
hosted syncs from a pinned commit.

State has one truth per kind: the durable DB owns drawings,
chart setup copies, indicator prefs, last view, and watchlist;
files under `$TPT_HOME/chart/` are a hash-verified export
mirror, never read back over the DB. TPT setup files stay
truth for trades; the chart mirror labels itself STALE rather
than going quietly wrong
([ADR-0028](adr/0028-setup-mirror-auto-refresh.md),
[ADR-0029](adr/0029-setup-overlay-import.md)).

UI invariants, owner-set:

- The bottom bar is locked down; ask before changing it.
- The indicators popover is for indicators only. New areas of
  the app go in the ellipsis (Manage) menu, encapsulated as
  hub sub-panes ([manage hub](../chart/docs/adr/manage-hub.md)).
- Log scale always; the live candle never anchors, breaks, or
  decides ([live candle](../chart/docs/adr/live-candle-never-decides.md)).
- Gesture math has one owner (`gesture.ts`): one pinch, one
  snap, one lock/timing. Tested gesture modules are protected;
  feel changes are phone-gated by the owner.
- Watchlist replaces favorites: one per-user list
  ([slide to pick](../chart/docs/adr/slide-to-pick.md)).

## Journal and publishing

The outbox is a SQLite queue: watcher turns monitor handoffs
into rows, worker delivers per channel (at-least-once only
across crash recovery; an ordinary send failure settles as
failed and is never resent), digest
summarizes at 20:00, feed publishes the monitor report and
heartbeat to Telegram only, sync mirrors setups, images, and
the outbox to the journal host. The journal app is a read-only
mirror: no login, no write endpoints, no secrets. Published
entry/exit/digest bodies carry anchor pairs so readers can
draw the same lines, and never venue, size, or P&L
([ADR-0030](adr/0030-published-anchor-pairs.md)); outcome tags
are price-based, never net-P&L-based
([ADR-0018](adr/0018-price-based-outcome-classification.md)).

## Ops

The repo is the source of truth and the live system runs from
a clone of main; user files live under `TPT_HOME`, code under
`TPT_REPO`, credentials outside both
([ADR-0008](adr/0008-repo-is-source-of-truth.md),
[ADR-0025](adr/0025-tpt-home-user-files.md),
[ADR-0041](adr/0041-tpt-repo-env.md)). Deploys pull main under
the monitor run lock; no lock, no pull (change process:
[AGENTS.md](../AGENTS.md)). A fresh copy bootstraps through
`BOOTSTRAP.md` and the
bootstrap CLI, which creates layout only: no credentials, no
schedules, no enabled monitor
([ADR-0027](adr/0027-bootstrap-ai-brief.md)).

Documentation has one home per question: README is behavior,
skill.md is the assistant rulebook, monitor-runbook.md is the
lean per-run procedure, ADRs are decision rationale, and
PRODUCT/DESIGN/SECURITY are principles, map, and threat model
([ADR-0042](adr/0042-product-design-security-doc-layer.md),
[ADR-0014](adr/0014-lean-monitor-runbook.md)). When code and
README disagree, the code is fixed to match the README.

## Non-goals

- No second client, second calculation source, or forked
  wrapper for any surface.
- No trading linkage from the hosted chart: Make-setup there
  is inert until a designed pipeline exists.
