# ADR-0014: Lean monitor runbook for the periodic job
Date: 2026-12-12 · Status: accepted.

## Context
The `trading-monitor` job runs every 30 minutes, 48 runs a day, and its agent read the full `skill.md` (about 67 KB, roughly 17k tokens) at the start of every run. Almost all of that reading is wasted on a routine run: the mechanical work is a deterministic script, and the agent's job is to run it, relay the report verbatim, honor the silence and heartbeat rules, and escalate what the script flags. The setup schema, creation flow, venue mechanics, and abstraction history in the skill matter for creating and editing setups, not for relaying a run. Measured monitor runs cost roughly 62k tokens, so the skill read is about a quarter of every run.

## Decision
A lean `monitor-runbook.md` at the repo root carries only what a periodic run needs: the run procedure, the relay and silence rules, the never list (no invented trades, no hand edits, no manual orders, no reformatting), venue-state meanings, and escalation. The monitor job reads the runbook every run and reads the full `skill.md` only on escalation: a NEEDS AGENT flag, a script crash, a missing or stale handoff, or a state the runbook does not cover. `skill.md` is unchanged and remains the rulebook for the assistant that creates and edits setups (ADR-0009). The runbook is a repo document the job is pointed at, not a second skill in the skill system, so it never auto-loads into other chats.

## Alternatives discarded
- Keep reading the full skill every run: safest context, but pays the full read 48 times a day for routine relays.
- Trim `skill.md` itself: the creation and edit flows genuinely need its depth; shrinking it to fit the monitor would weaken the assistant that designs setups.
- A `skills/` folder holding both documents: tidier in the abstract, but two files do not need a folder, and moving `skill.md` would churn the live symlink, job bodies, and every pointer for no functional gain. Revisit if a third domain document appears.

## Tradeoffs accepted
- An anomaly run reads the full skill mid-incident, so escalation is slower than having it already in context. Accepted: anomalies are rare, routine runs are 48 a day, and the runbook's first escalation step is to surface the flag loudly before reading further, so nothing waits on the read.
- Two documents now describe the monitor's behavior at different depths, so they can drift. Mitigated by scope: the runbook states procedure and prohibitions only, and defers all mechanics to the skill and README.

## Consequences
- Routine monitor runs drop roughly 15k tokens each.
- The job body points at `monitor-runbook.md`; the repo copy of the schedule definition and the live job are updated together.
- New periodic jobs in this system get a lean runbook of their own rather than reading the full skill, following the same escalation pattern.
