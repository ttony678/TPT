# Chart hosting decision

Tony, Dec 20, 2026: initial hosting is fully baked into the agent VM. Another Muse clones TPT, creates its own Space on top of TPT chart core. Later, host web app + web server outside Space.

Packaged Dec 20 2026 (TPT ADR-0026): core now lives in the
TPT repo at chart/core/ with chart/bootstrap.py init|doctor;
another Muse clones TPT, bootstraps TPT_HOME, creates its own
Space wrapper per chart/README.md. User files stay
$TPT_HOME/chart; no chart/data in repo.

Platform fact (verified Dec 20, 2026): each Space runs on a separate
host/container with its own filesystem and DB, not the agent VM
filesystem. Same absolute paths are shadow copies. Symlinks resolve
inside the Space host and never reach VM user files. Bridges must
export/import explicitly with hashes and conflict handling until a
shared mount or hosted server exists. Setting the same `TPT_HOME`
string in a Space does not share files.
Consequence: the Space gets a verbatim synced core copy and its
own shadow chart store; VM user files move only through the
explicit hash-guarded export/import bridge (chart-data-home.md),
never through a path, env var, or symlink.
