# ADR-0021: Incident/revert eval replays production bugs against the suite
Date: 2026-12-14 · Status: accepted

## Context
Mutation testing (Dec 13, 2026 audit) measures whether tests kill synthetic faults. It does not measure whether the suite still catches the real bugs this system actually shipped: partial-fill repair blindness, the guessed orderList shape, duplicate clientId acceptance, numeric-string timestamps, hedge-leg TP/SL stripping, cap counting, above-1h triggers, net-based outcome classification. Agentic best-practices research (Dec 13) pointed at outcome-based verification; the owner picked incident/revert eval next.

## Decision
`evals/incidents.py` is a registry of real incidents. Each entry carries a minimal revert (exact string replacements reintroducing the bug) and the expected test file(s). `evals/run_incident_eval.py` copies the repo to a temp dir per incident, applies the revert, runs only the expected tests, and reports caught (tests fail) vs escaped (tests pass). Exit is nonzero on any escape; a revert snippet that no longer matches exactly once is a stale patch and fails loudly by name, in the runner and in the suite (`execution/tests/test_incident_eval.py`).

Process rule: every production bug fix adds an incident entry in the same PR. An escape is a finding: add the missing test, or document the gap with a reason in the registry.

## Alternatives discarded
- Reverting whole fix commits with git: fix commits bundle tests, docs, and refactors; the revert would remove the very tests being measured and rarely applies cleanly to current code.
- Running the full suite per incident: slower, and a failure anywhere would mask which guard actually caught the incident. Expected-file runs keep attribution sharp.
- Synthetic fault injection only (mutation testing): already done; it cannot know which faults history proved matter.

## Tradeoffs accepted
- Revert snippets are coupled to current code text; refactors must update them. That coupling is deliberate: the suite guard makes staleness loud instead of silent.
- A caught incident proves the named tests fail on that exact revert, not that every variant of the bug is covered.
- The eval runs on demand, not in the periodic monitor; it copies the repo per incident and is bounded by per-file test timeouts.

## Consequences
- Catch rate is a number the owner can watch: 8/8 at introduction (Dec 14, 2026), after the hedge-leg incident initially escaped against the wrong test files and was repointed at `test_broker.py`, where it is caught.
- New production bugs leave a permanent regression scenario, not just a test.
