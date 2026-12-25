# Manage hub: encapsulated sub-panes, indicators only

Tony Dec 25 2026 picked "Manage A hub, recommended picks"
from the encapsulation proposal. The ellipsis opens a short
hub index (no scroll at phone height); each app area is its
own sub-pane inside the same dialog shell, back chevron
returns to the hub, X/backdrop/Escape closes from anywhere,
and reopening always lands on the hub.

Hub rows carry live summaries so the glance needs no tap:
Watchlist (count), Setups (live/watching counts, amber STALE
badge when the mirror is stale, staleness never hides behind
a tap), Drawings · symbol (count), Refresh chart (direct
one-tap action row with as-of/stale label, spinner while
fetching), Chart data & sync (drawing/setup counts or
unreachable), Tools. Sub-panes render the former sections
verbatim: Watchlist (embedded component, prices/sort/edit/
star-remove, tap-to-load closes everything; desktop panel
and ticker-search stars unchanged), Setups (freshness
subtitle, this-ticker + all-setups rows, STALE banner,
unreadable warning, Sync button), Drawings (list +
remove-all, still no confirm, undo exists), Chart data &
sync (counts, hashes, migrate, sync mirror), Tools (debug
log toggle; landing spot for future settings, while a future
area gets its own hub row + pane).

Indicators cleanup, same pick: the indicators popover is
indicators only. "Remove N drawings" left the mobile
Indicators sheet (removal keeps the Drawings pane,
tap-select trash, desktop rail, and right-click doors), and
Positions + P&L/qty toggles moved from the indicators list
(mobile sheet and desktop header) into the Setups pane
header. Toggle state/persistence unchanged; placement is
one def list split by `showWhen: "setups"` in prefs.ts.

Seam: `TptPanel` now returns hub summaries + pane nodes
(`setupsSummary`, `setupsPane`, `dataSummary`,
`chartDataPane`) instead of subtitle/section/card; the
hosted stub returns nulls and the hub omits Setups and
Chart data rows, title "Chart tools". Bottom bar locked
and untouched. Phone-gated: Tony checks on his phone
before prod.
