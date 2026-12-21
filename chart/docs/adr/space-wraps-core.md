# Space wraps core, never forks
Changes land core engine, auto-sync Space same turn.
Space runs core calculations live, render ported.
Minimum logic outside core. Pass into engine wherever possible.
Sync strategy explicit in chart/README.md (Dec 20 2026,
ADR-0026): live clone chart/core preferred, else verbatim
byte-identical synced copy, PORTED_FROM render() sha gate,
core first then wrapper same turn.
