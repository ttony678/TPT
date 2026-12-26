# Architecture decision records

Why this system is the way it is. The README says what the system is now, `skill.md` says how the assistant acts, `docs/PRODUCT.md` / `docs/DESIGN.md` / `docs/SECURITY.md` hold principles, experience intent plus map/invariants, and threat model (ADR-0042), and these records say why each load-bearing choice was made, what was discarded, and which tradeoffs were accepted.

## How to use them

Before proposing or building in an area, read this index and the records touching that area. A proposal either fits them, or explicitly supersedes one with a new record explaining why the old reasoning no longer holds. History is never edited silently: a changed decision gets a new ADR, and the old one is marked superseded with a pointer to its replacement. Numbers are assigned as the next integer and never reused.

Each record follows one format:

```
# ADR-NNNN: Title
Date: YYYY-MM-DD · Status: accepted | superseded by ADR-MMMM

## Context
## Decision
## Alternatives discarded
## Tradeoffs accepted
## Consequences
```

Keep records short and concrete. Engineering reasoning only: no hostnames, account details, credentials, or personal details; this repo is public.

## Index

| # | Title | Date | Status |
|---|---|---|---|
| [0001](0001-setup-file-is-the-contract.md) | The setup file is the contract; no LLM in the execution loop | 2026-11 | accepted |
| [0002](0002-deterministic-polling-monitor.md) | Deterministic polling monitor on a 30-minute cron | 2026-11 | accepted |
| [0003](0003-manual-kill-switch-no-loss-limit.md) | Manual kill switch, no daily loss limit, accepted blind risk | 2026-11-24 | accepted |
| [0004](0004-log-scale-exact-ohlc-anchors.md) | Log scale always; anchors are exact OHLC values | 2026-11-25 | accepted |
| [0005](0005-above-1h-triggers-bitunix-only.md) | Above-1h close triggers are Bitunix-only | 2026-11-27 | accepted |
| [0006](0006-journal-readonly-outbox-addon.md) | Journal is a read-only mirror; publishing is a separate outbox add-on | 2026-12-06 | accepted |
| [0007](0007-instrument-broker-entry-abstractions.md) | Instrument, Broker, and Entry abstractions; checker dispatch by instrument | 2026-12-10 | accepted |
| [0008](0008-repo-is-source-of-truth.md) | The repo is the source of truth; the live system runs from the clone | 2026-12-11 | accepted (data half superseded by ADR-0025) |
| [0009](0009-readme-spec-skill-rulebook.md) | README is the human spec; skill.md is the execution rulebook | 2026-12-11 | accepted |
| [0010](0010-reconciliation-outbox-write-ahead-intent.md) | Reconciliation for trading, outbox for publishing, write-ahead intent for multi-step venue operations | 2026-12-11 | accepted |
| [0011](0011-agent-boundary-cli-mutations.md) | Agent boundary: mutations go through CLIs | 2026-12-11 | accepted |
| [0012](0012-level-abstraction.md) | Level abstraction for trigger and exit evaluation | 2026-12-11 | accepted |
| [0013](0013-same-direction-adds-locked-out.md) | Same-direction adds locked out until a tranche design exists | 2026-12-11 | accepted |
| [0014](0014-lean-monitor-runbook.md) | Lean monitor runbook for the periodic job | 2026-12-12 | accepted |
| [0015](0015-context-budget-frequency-judgment.md) | Agent context budget follows frequency and judgment | 2026-12-12 | accepted |
| [0016](0016-placement-idempotency-clientid-intent.md) | Placement idempotency via Bitunix clientId write-ahead intent | 2026-12-12 | accepted |
| [0017](0017-create-cli-intent-in-file-out.md) | Setup creation goes through a CLI; intent in, file out | 2026-12-13 | accepted |
| [0018](0018-price-based-outcome-classification.md) | Outcome classification and percent tag are price-based | 2026-12-13 | accepted |
| [0019](0019-telegram-monitor-feed.md) | Monitor report feed goes to Telegram through the outbox | 2026-12-13 | accepted |
| [0020](0020-telegram-html-bold.md) | Telegram renders bold markers as HTML bold at send time | 2026-12-14 | accepted |
| [0021](0021-incident-revert-eval.md) | Incident/revert eval replays production bugs against the suite | 2026-12-14 | accepted |
| [0022](0022-close-intent-per-action-logging.md) | Exit-close intent for attribution; per-action run logging | 2026-12-18 | accepted |
| [0023](0023-stated-price-tick-rounding.md) | User-stated order prices tick-round favorable-side at create/edit | 2026-12-20 | accepted |
| [0024](0024-manual-market-close-cli.md) | Single-setup manual market close is a CLI, closed_manual | 2026-12-20 | accepted |
| [0025](0025-tpt-home-user-files.md) | User files live under TPT_HOME, outside the repo | 2026-12-20 | accepted |
| [0026](0026-chart-core-in-repo.md) | Chart core packaged in the repo, user files in TPT_HOME | 2026-12-20 | accepted |
| [0027](0027-bootstrap-ai-brief.md) | Whole-system bootstrap CLI and generated AI setup brief | 2026-12-20 | accepted |
| [0028](0028-setup-mirror-auto-refresh.md) | Setup mirror auto-refresh; stale is labeled, never silent | 2026-12-20 | accepted |
| [0029](0029-setup-overlay-import.md) | TPT setups auto-overlay the chart; stale labeled on-chart | 2026-12-20 | accepted |
| [0030](0030-published-anchor-pairs.md) | Published bodies carry anchor pairs; Discord indent survives | 2026-12-20 | accepted |
| [0031](0031-candle-contract.md) | Candle contract: checker bars named by role, fresh now_price, monotonic watermarks | 2026-12-22 | accepted |
| [0032](0032-order-and-partial-fill-safety.md) | Unresolved orders settle first; a partial is never a full entry or an archive | 2026-12-22 | accepted (partial handling superseded by ADR-0038) |
| [0033](0033-exit-coverage-by-role.md) | Bars needed, probed, and blocked by role; TP/SL closes checked while blind | 2026-12-22 | accepted (partial rows superseded by ADR-0038) |
| [0034](0034-one-order-submit-path.md) | One order-submit path; a move sizes its replacement after the cancel | 2026-12-22 | accepted (remainder sizing superseded by ADR-0038; extended by ADR-0040) |
| [0035](0035-end-to-end-fake-venue.md) | Whole-trade tests on a fake venue; unknown orders, short fills, unseen closes, refusals | 2026-12-22 | accepted |
| [0036](0036-feed-down-error-and-retry.md) | Feed-down positions render in ERROR; retries every five minutes until the next poll | 2026-12-22 | accepted |
| [0037](0037-no-archive-while-ours-open-or-resting.md) | No archive while any of ours is open or resting; a completed partial records its full size | 2026-12-22 | accepted (extended by ADR-0038) |
| [0038](0038-first-partial-fill-is-the-whole-trade.md) | The first partial fill is the whole trade | 2026-12-22 | accepted |
| [0039](0039-one-lost-order-settlement.md) | One function settles a lost order | 2026-12-22 | accepted |
| [0040](0040-one-path-for-every-entry-order.md) | One path for every entry order; the guards that differ are a table | 2026-12-22 | accepted |
| [0041](0041-tpt-repo-env.md) | TPT_REPO names the clone; TPT_HOME names user files | 2026-12-21 | accepted |
| [0042](0042-product-design-security-doc-layer.md) | PRODUCT, DESIGN, SECURITY doc layer above README and skill | 2026-12-25 | accepted |
| [0043](0043-manual-kill-switch-cli.md) | Manual close-all kill switch is a CLI, Bitunix v1 | 2026-12-25 | accepted |
| [0044](0044-missed-trigger-catch-up.md) | Missed triggers catch up when still valid | 2026-12-25 | accepted |
