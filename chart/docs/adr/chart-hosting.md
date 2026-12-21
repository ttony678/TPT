# Chart hosting decision

Tony, Dec 20, 2026: initial hosting is fully baked into the agent VM. Another Muse clones TPT, creates its own Space on top of TPT chart core. Later, host web app + web server outside Space.

Packaged Dec 20 2026 (TPT ADR-0026): core now lives in the
TPT repo at chart/core/ with chart/bootstrap.py init|doctor;
another Muse clones TPT, bootstraps TPT_HOME, creates its own
Space wrapper per chart/README.md. User files stay
$TPT_HOME/chart; no chart/data in repo.
