# ADR-0042: PRODUCT, DESIGN, SECURITY doc layer above README and skill
Date: 2026-12-25 · Status: accepted

## Context
This extends ADR-0009, which split behavior (README) from
assistant rules (skill.md),
with ADRs holding rationale. Nothing held the layer an agent
checks before proposing anything: what the product is for, how
the subsystems fit and which invariants must not break, and what
must never happen security-wise. Those principles were scattered
across a README Principles list, AGENTS.md, and individual ADRs,
so a proposal could violate one without any single file saying so.

## Decision
Three short files own that layer, one home per question:
`docs/PRODUCT.md` (principles and non-goals a change is judged
against), `docs/DESIGN.md` (experience intent first, then one
map with subsystem sections: trading engine, chart, journal/publishing,
ops; invariants and non-goals, linking ADRs for why instead of
restating it), and
`docs/SECURITY.md` (threat model, boundaries, accepted risks).
README remains the behavior spec and skill.md the assistant
rulebook; README's Principles list is replaced by a pointer here
so principles have one home. A subsystem earns its own DESIGN.md
only when its section outgrows the single map.

## Alternatives discarded
- Keep principles in README: mixes spec with judgment criteria,
  and the list duplicated PRODUCT the moment both existed.
- Per-subsystem DESIGN files now: the cross-subsystem boundaries
  are the valuable part, and one readable map keeps them visible.
- Put the threat model in AGENTS.md: agent instructions are
  process; accepted risks need a durable home any reviewer reads.

## Tradeoffs accepted
- One more layer to keep current; a principle change updates
  PRODUCT in the same change, and a decision it invalidates gets
  a superseding ADR.
- DESIGN must link, not copy, ADR reasoning, or it becomes a
  second, drifting rationale store.

## Consequences
- Agents read PRODUCT, DESIGN, and SECURITY before proposing
  (AGENTS.md read-first list).
- Accepted risks are named in SECURITY and change only on the
  owner's word.
