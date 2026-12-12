# ADR-0015: Agent context budget follows frequency and judgment
Date: 2026-12-12 · Status: accepted.

## Context
ADR-0014 gave the periodic monitor job a lean runbook instead of the full `skill.md`, because it runs 48 times a day and a routine run exercises almost no judgment: run the deterministic script, relay the report, escalate flags. That raised the general question: which agent interactions get lean instructions, and which get the full rulebook? Without a stated rule, a future change could lean-ify setup creation to save tokens, or hand a new periodic job the full skill because that is what the monitor used to read. Both would be wrong for opposite reasons.

## Decision
Classify agent interactions by frequency and judgment, and budget context accordingly:

- **Frequent and routine** (the monitor; any future periodic job): a lean runbook carrying procedure and prohibitions only, with escalation to the full rulebook on anomaly. Token cost multiplies by frequency and judgment per run is near zero, so optimize hard; the escalation path is what makes the lean end safe.
- **Infrequent and judgment-heavy** (creating setups, adjusting live trades): the full `skill.md` every time, no lean version. These happen a few times a day at most, the cost of a wrong anchor or a misread rule dwarfs any token saving, and re-reading the current full logic on each interaction is what keeps it fresh.
- **Builds** (changing this system): `README.md` plus the decision records touching the area, per `AGENTS.md`. Infrequent and judgment-heavy, and the reading is the point.

The principle: spend tokens where decisions are made, starve the loops that only relay.

## Alternatives discarded
- One instruction set for every interaction: either the periodic jobs pay full-context cost 48 times a day, or creation and edits lose the depth their judgment needs.
- Lean versions of everything, optimized uniformly: saves the least where it matters most; a setup created from a summary is a correctness risk bought with trivial savings.
- Recording only the monitor case (ADR-0014) and leaving the rest implicit: protects the frequent end, leaves the judgment-heavy end looking like an oversight waiting to be "optimized."

## Tradeoffs accepted
- More than one instruction document to keep accurate, with drift risk between depths. Mitigated by scope: runbooks state procedure and prohibitions and defer mechanics to the skill and README.
- The classification is a judgment call per interaction, not a formula; a borderline job (frequent but occasionally judgment-heavy) needs its escalation path designed, not assumed.

## Consequences
- Setup creation and trade adjustment stay full-context on purpose, not by oversight. Proposals to trim them for token savings should be refused on this record.
- New periodic jobs get a lean runbook with an escalation path from the start, following ADR-0014's pattern.
- When an interaction changes class (a routine job gains judgment, or a judgment task becomes frequent), its instruction set is revisited and the change recorded here or in a superseding record.
