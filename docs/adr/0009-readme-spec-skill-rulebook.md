# ADR-0009: README is the human spec; skill.md is the execution rulebook
Date: 2026-12-11 · Status: accepted · Backfilled 2026-12-12.

## Context
One document was trying to be both the human-readable specification of the whole system and the operative instructions for the assistant creating setups. It served neither reader well, and a mirror's assistant and a human reviewer need different things.

## Decision
The README is the human-readable spec: how the monitor works, the report, venues in depth, safety invariants, known limitations. `skill.md` is trimmed to what the assistant needs to make trading possible: schema, creation and edit flows, safety invariants, kill switch, appendices. The code implements the README spec; when code and README disagree, the code is fixed to match the README. Decision rationale lives in `docs/adr/` (this folder), neither in the spec nor the rulebook.

## Alternatives discarded
- One combined document: too long for the assistant to load per task, too operative for a human reviewing behavior.
- Skill as the only spec: mirrors and reviewers would have to reverse-engineer behavior from instructions written for an LLM.

## Tradeoffs accepted
- Two documents to keep consistent; a behavior change updates README, skill, or both, and the split must be judged each time.
- Because the skill is symlinked live (ADR-0008), skill edits take effect on merge and pull, before any separate review of their runtime effect.

## Consequences
- The README can state limitations and tradeoffs plainly for humans; the skill stays terse and imperative.
- ADRs record why; README records what; skill records how the assistant acts.
