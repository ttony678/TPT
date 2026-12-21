# Indicator prefs persist + dataset cache bound

Tony Dec 20 2026: defaults liked, but taking Trends off
should stay off on restart. Also asked what caching exists
and that it not endlessly bloat (LRUs etc.).

Indicator toggles (Space wrapper concern; core static HTML
resets toggles per render, core sync pending): the full set
(Midpoints/Opens/FVG/FVG 🚫/Trends/Trends 💥/Trends
🚫/Positions/P&L-qty) saves server-side on every flip
(indicator_prefs singleton, migration 0007,
getIndicatorPrefs/saveIndicatorPrefs) and restores on open,
merged over the core defaults key by key so a later-added
toggle or corrupt value falls back to its default. No saved
row = core defaults untouched. Chart queries wait for the
restore so a turned-off indicator never flashes on; a flip
made before the restore lands wins; a failed restore falls
through on defaults. No push: another open chart keeps its
toggles until reopened, same as last ticker/timeframe.
Server-side like drawings/setups/last_view, syncs across
devices.

Caching inventory (what actually exists): server dataset
cache one row per symbol+tf, served only while
period-current and contiguous, manual refresh forces core,
stale row labeled on failure; client query cache fresh
until period end, 30min gc; per-dataset in-memory
precompute rebuilt per dataset. Bound added this turn:
dataset cache capped at 50 rows, oldest-fetch eviction on
write (favorites are 25). Not true LRU: cache hits must not
touch as_of, it doubles as the period-freshness stamp.
