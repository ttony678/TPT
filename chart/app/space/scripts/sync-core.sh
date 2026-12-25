#!/usr/bin/env bash
# Sync the core chart engine into this Space, verbatim.
# Changes land in core first ({{TPT_DIR}}/chart/core), then run this.
# Never edit server/src/core/ by hand; it must stay byte-identical.
# The client (App.tsx + modules) is the one UI source; template ==
# Space == hosted is proven by the TEMPLATE.json manifest hashes,
# not by a render stamp (chart/docs/adr/render-removal.md).
set -euo pipefail
CORE="${TPT_CORE_DIR:-{{TPT_DIR}}/chart/core}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/server/src/core"
mkdir -p "$DEST"

# The vendored Lightweight Charts library syncs with core so the
# synced copy stays a complete verbatim core tree. Obsolete
# pre-reorg library locations (top-level standalone files) are
# removed so only vendor/ remains.
LIB="vendor/lightweight-charts-4.2.0.standalone.js"
mkdir -p "$DEST/vendor"
rm -f "$DEST/lightweight-charts.standalone.production.js" \
      "$DEST/lightweight-charts.standalone.js" \
      "$DEST/lightweight-charts-4.2.0.standalone.js"
cp "$CORE/analysis_chart.py" "$CORE/theme.json" "$CORE/chart_store.py" "$DEST/"
cp "$CORE/$LIB" "$DEST/$LIB"
echo "core:"
sha256sum "$CORE/analysis_chart.py" "$CORE/theme.json" "$CORE/chart_store.py" "$CORE/$LIB"
echo "synced copy:"
sha256sum "$DEST/analysis_chart.py" "$DEST/theme.json" "$DEST/chart_store.py" "$DEST/$LIB"
cmp "$CORE/analysis_chart.py" "$DEST/analysis_chart.py"
cmp "$CORE/theme.json" "$DEST/theme.json"
cmp "$CORE/chart_store.py" "$DEST/chart_store.py"
cmp "$CORE/$LIB" "$DEST/$LIB"
echo "sync ok: byte-identical"
