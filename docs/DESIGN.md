# Design

How TPT should feel to use, and the map underneath that
feeling. Principles: [PRODUCT.md](PRODUCT.md). Threat
model: [SECURITY.md](SECURITY.md). Behavior:
[README](../README.md). Assistant rules:
[skill.md](../skill.md). Why: the [ADRs](adr/README.md) and
[chart ADRs](../chart/docs/adr/), linked here, never
restated. Procedure lives in the
[monitor runbook](../monitor-runbook.md), not here.

## Experience intent

The chart is the owner's analysis surface, used in short
bursts, often on a phone, between other things. It should
be simple, very performant
([perf batches](../chart/docs/adr/perf-batches.md),
[lazy indicators](../chart/docs/adr/lazy-indicators.md)),
and minimally customizable.
Efficiency and speed beat configurability: the fastest path
from opening the chart to a judged read to a stated setup
wins, and every feature pays rent against that path.

- **Setups are created and edited on the chart.** The path
  from a judged read to a stated setup stays on the chart:
  create and edit setups there, with visualization overlays
  for waiting setups and active positions (trigger, entry,
  target, stop, exit) drawn against the candles. That
  creation lives in the owner's Space; the hosted chart's
  Make-setup stays inert with no trading linkage
  (exclusions below). Today the chart saves a chart-local
  copy or a spec and only the assistant CLIs write setup
  files; direct chart writing is follow-up toward this
  intent, never implied as built.
- **Future: positions on the chart.** When the chart is
  connected to the trading engine, it gets a place to view
  existing positions and close them, maybe manage them
  entirely. Future vision only: no such surface exists
  today, and the hosted chart remains fenced with no
  trading linkage unless and until it is connected by
  design (exclusions below).
- **Minimal indicators, by request only.** Only the
  indicators necessary to trade this system exist. A new
  indicator must be requested by the owner and justified
  against the system; it is never added because it is
  available or fashionable.
- **No custom script indicators.** No user scripting
  language, no plugin indicators. What the chart computes,
  the system owns, tests, and can explain.
- **Minimal customization.** Settings exist where the
  owner's workflow genuinely differs, not as a surface for
  preference. Defaults are the design.
- **Locked chrome.** The bottom bar is locked; ask before
  changing it. The indicators popover is indicators only.
  New areas of the app go in the ellipsis Manage hub
  ([manage hub](../chart/docs/adr/manage-hub.md)).
- **Feel is verified on the phone.** Gesture and layout
  changes are phone-gated by the owner; a probe pass is not
  a feel pass.
- **Honest state.** Stale data labels itself STALE, blind
  feeds say so, and the live candle never decides
  ([live candle](../chart/docs/adr/live-candle-never-decides.md)).
  The UI never presents a guess as a fact.

The same intent governs the rest of the system: one setup
language across instruments, as similar an interface as
possible, venue differences explicit rather than hidden
([PRODUCT.md](PRODUCT.md)).

## The map

```text
chat words -> setup file -> deterministic monitor -> venue
                  |                |
                  |                +-> report -> outbox -> journal
                  +-> chart overlay/mirror
chart core + one client -> Space wrapper / hosted chart
```

The setup file is the boundary: the assistant turns words
into files, deterministic code executes files, the journal
only reads copies. Publishing and journal are an add-on;
either can vanish and trading continues
([ADR-0006](adr/0006-journal-readonly-outbox-addon.md)).
One file with subsystem sections: the boundaries between
subsystems are the design, and one map keeps them visible.
A subsystem earns its own DESIGN.md when its section
outgrows this file.

### Trading engine

Setup files are the contract; finished setups archive,
never delete. Checkers judge closed bars on each
instrument's own timeframe grid; the monitor places and
reconciles orders and writes the frozen report. Signed and
order traffic goes through a signer on a separate host;
public market data is fetched directly, except IBKR bars,
which come through its gateway.

Invariants future-us will be tempted to undo:

- Setup-file and venue mutations go through a CLI that
  locks, validates, executes, and reports, holding the
  monitor run lock
  ([ADR-0011](adr/0011-agent-boundary-cli-mutations.md)).
  Other stores keep their own locks.
- Placement is idempotent where the venue allows it, and
  fails stop where it does not; an ambiguous outcome never
  retries blind
  ([ADR-0016](adr/0016-placement-idempotency-clientid-intent.md)).
- An invalid setup fails closed; no field defaults into a
  trade. Reconciliation serves trading, the outbox serves
  publishing only
  ([ADR-0010](adr/0010-reconciliation-outbox-write-ahead-intent.md)).
- One order-submit path, exit coverage by role, first
  partial fill is the whole trade
  ([ADR-0034](adr/0034-one-order-submit-path.md),
  [ADR-0033](adr/0033-exit-coverage-by-role.md),
  [ADR-0038](adr/0038-first-partial-fill-is-the-whole-trade.md)).
- Bars are named by role, freshness judged from the newest
  closed bar, watermarks monotonic
  ([ADR-0031](adr/0031-candle-contract.md)). A blind feed
  evaluates nothing and is reported, never guessed around
  ([ADR-0036](adr/0036-feed-down-error-and-retry.md)).
- Above-1h close triggers are Bitunix-only
  ([ADR-0005](adr/0005-above-1h-triggers-bitunix-only.md));
  crypto evaluates on spot closes unless a setup declares
  otherwise (README).
- Nothing archives while our order or position is open or
  resting
  ([ADR-0037](adr/0037-no-archive-while-ours-open-or-resting.md)).
- Whole-trade tests run real code against a fake venue;
  production bugs add an incident eval
  ([ADR-0035](adr/0035-end-to-end-fake-venue.md),
  [ADR-0021](adr/0021-incident-revert-eval.md)).

### Chart

One calculation source (`chart/core/`), one UI source
shared byte-identical by template, Space wrapper, and
hosted chart. No standalone client, no forked wrapper
([render removal](../chart/docs/adr/render-removal.md),
[space wraps core](../chart/docs/adr/space-wraps-core.md));
hosted syncs from a pinned commit.

One truth per data kind: the durable DB owns drawings,
chart setup copies, prefs, last view, and watchlist; files
are a hash-verified export, never read back over the DB
except through the guarded import. TPT setup files stay
truth for trades; a stale mirror labels itself STALE
([ADR-0028](adr/0028-setup-mirror-auto-refresh.md)).
Gesture math has one owner; one per-user watchlist
([slide to pick](../chart/docs/adr/slide-to-pick.md)).

### Journal and publishing

The journal is a public, read-only mirror: no login, no
write endpoints, no secrets. Published messages carry
anchor pairs and never venue, size, or P&L
([ADR-0030](adr/0030-published-anchor-pairs.md)); outcome
tags are price-based
([ADR-0018](adr/0018-price-based-outcome-classification.md)).
The verbatim monitor report is private content that is
publicly readable by message ID anyway; that exposure is
stated in [SECURITY.md](SECURITY.md), not hidden here.

### Ops

Repo is source of truth, live runs from main, user files
and credentials live outside the clone
([ADR-0008](adr/0008-repo-is-source-of-truth.md),
[ADR-0025](adr/0025-tpt-home-user-files.md)). Deploys pull
main under the monitor run lock; no lock, no pull. A fresh
copy bootstraps layout only: no credentials, no schedules,
no enabled monitor
([ADR-0027](adr/0027-bootstrap-ai-brief.md)).

One home per question: README behavior, skill.md assistant
rules, runbook procedure, ADRs rationale, PRODUCT/DESIGN/
SECURITY principles, intent and map, threat model
([ADR-0042](adr/0042-product-design-security-doc-layer.md)).
Code and README disagree: fix the code.

## Exclusions and non-goals

Explicitly out of scope or accepted for now, owner-set
Dec 25, 2026; revisit only on the owner's word:

- No second client, calculation source, or forked wrapper.
- No custom script indicators, plugin system, or
  customization surface beyond requested settings.
- No trading linkage from the hosted chart until a designed
  pipeline exists; Make-setup there is inert. Hosted
  entitlement and auth controls are owned by the hosting
  repo, not designed or verified here.
- Journal exposure is accepted as built: the public journal
  shows size, P&L, stops, targets, images, pending setups' triggers and levels, leverage, notes and reviews, and test trades by direct route,
  and verbatim
  monitor detail is publicly readable by message ID through
  unfiltered message-level routes. Filtering is deferred
  design work.
- The signer host also serves the public journal by default;
  separating them is deferred.
- No automatic kill switch or loss limit; the manual
  close-all is a CLI with a dry-run listing and an exact
  confirmation phrase (ADR-0043), and the incident procedure
  is written ([INCIDENT.md](INCIDENT.md)). No design may
  assume an automatic halt.
