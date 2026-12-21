# Space wraps core, never forks
Changes land core engine, auto-sync Space same turn.
Space runs core calculations live, render ported.
Minimum logic outside core. Pass into engine wherever possible.
Sync strategy explicit in chart/README.md (Dec 20 2026,
ADR-0026): verbatim byte-identical synced copy inside the Space,
PORTED_FROM render() sha gate, core first then wrapper same turn.
Platform fact (verified Dec 20, 2026): each Space runs on a separate
host/container with its own filesystem and DB, not the agent VM
filesystem. Same absolute paths are shadow copies. Symlinks resolve
inside the Space host and never reach VM user files. Bridges must
export/import explicitly with hashes and conflict handling until a
shared mount or hosted server exists. Setting the same `TPT_HOME`
string in a Space does not share files.
