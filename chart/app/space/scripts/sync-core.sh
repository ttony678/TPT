#!/usr/bin/env bash
# Sync the core chart engine into this Space, verbatim.
# Changes land in core first ({{TPT_DIR}}/chart/core), then run this.
# Never edit server/src/core/ by hand; it must stay byte-identical.
# The client (App.tsx + modules) is the one UI source; template ==
# Space == hosted is proven by the TEMPLATE.json manifest hashes,
# not by a render stamp (chart/docs/adr/render-removal.md).
#
# After a successful sync, .core-sync-manifest records sha256 hashes
# of the synced files. On subsequent runs, if any synced file was
# hand-edited (hash differs from manifest), the script refuses to
# overwrite. Use --force as first arg to override this protection
# (rewrites the manifest after syncing).
#
# Protection starts once a manifest exists; a first-ever sync on a
# legacy Space without a manifest proceeds normally and creates one.
set -euo pipefail

FORCE=0
if [ "${1:-}" = "--force" ]; then
    FORCE=1
    shift
fi

CORE="${TPT_CORE_DIR:-{{TPT_DIR}}/chart/core}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/server/src/core"
MANIFEST="$DEST/.core-sync-manifest"

SYNC_FILES=(
    "analysis_chart.py"
    "theme.json"
    "chart_store.py"
    "vendor/lightweight-charts-4.2.0.standalone.js"
)

mkdir -p "$DEST"

# Hand-edit check: if manifest exists, verify synced files are untouched.
if [ -f "$MANIFEST" ] && [ "$FORCE" -eq 0 ]; then
    DIRTY=()
    while IFS='  ' read -r expected_hash filepath; do
        fullpath="$DEST/$filepath"
        if [ ! -f "$fullpath" ]; then
            DIRTY+=("$filepath (missing)")
        else
            actual_hash=$(sha256sum "$fullpath" | cut -d' ' -f1)
            if [ "$actual_hash" != "$expected_hash" ]; then
                DIRTY+=("$filepath (hand-edited)")
            fi
        fi
    done < "$MANIFEST"
    if [ ${#DIRTY[@]} -gt 0 ]; then
        echo "ERROR: hand-edited core copy detected, refusing to overwrite:" >&2
        for f in "${DIRTY[@]}"; do
            echo "  $f" >&2
        done
        echo "Use --force to override (will discard edits and rewrite manifest)." >&2
        exit 1
    fi
elif [ ! -f "$MANIFEST" ]; then
    HAS_EXISTING=0
    for f in "${SYNC_FILES[@]}"; do
        if [ -f "$DEST/$f" ]; then
            HAS_EXISTING=1
            break
        fi
    done
    if [ "$HAS_EXISTING" -eq 1 ]; then
        echo "note: no .core-sync-manifest found; first sync will create one (hand-edit protection starts now)"
    fi
fi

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

# Remove leftover editor backups (.orig, .rej) from dest tree.
CLEANED=0
for pattern in "*.orig" "*.rej"; do
    for found in "$DEST"/$pattern "$DEST"/vendor/$pattern; do
        if [ -f "$found" ]; then
            rm -f "$found"
            echo "cleaned: $(basename "$found")"
            CLEANED=$((CLEANED + 1))
        fi
    done
done
if [ "$CLEANED" -gt 0 ]; then
    echo "removed $CLEANED editor backup file(s)"
fi

# Write manifest for hand-edit protection on next sync.
> "$MANIFEST"
for f in "${SYNC_FILES[@]}"; do
    sha256sum "$DEST/$f" | sed "s|$DEST/||" >> "$MANIFEST"
done
echo "manifest written: $MANIFEST"
