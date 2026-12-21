#!/usr/bin/env bash
# Sync the core chart engine into this Space, verbatim.
# Changes land in core first ({{TPT_DIR}}/chart/core), then run this.
# Never edit server/src/core/ by hand; it must stay byte-identical.
#
# Port stamp: client/src/App.tsx carries PORTED_FROM, the sha256 of
# core render()'s source segment that the JS port was checked against.
# If core render() changed since, this script fails and prints the
# render diff (previous synced copy vs core) so the port gets the
# look. Port/review it, update PORTED_FROM in App.tsx, rerun.
set -euo pipefail
CORE="${TPT_CORE_DIR:-${HOME}/workspace/tpt/chart/core}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/server/src/core"
APP="$ROOT/client/src/App.tsx"
mkdir -p "$DEST"

render_sha() {
  python3 - "$1" <<'EOF'
import ast, hashlib, sys
src = open(sys.argv[1]).read()
for node in ast.parse(src).body:
    if isinstance(node, ast.FunctionDef) and node.name == "render":
        print(hashlib.sha256(ast.get_source_segment(src, node).encode()).hexdigest())
        break
else:
    sys.exit("render() not found in " + sys.argv[1])
EOF
}

CORE_RENDER_SHA="$(render_sha "$CORE/analysis_chart.py")"
PORTED_FROM="$(grep -oE 'PORTED_FROM: render\(\) sha256 [0-9a-f]{64}' "$APP" | grep -oE '[0-9a-f]{64}' || true)"
if [ -z "$PORTED_FROM" ]; then
  echo "sync failed: no PORTED_FROM stamp in client/src/App.tsx" >&2
  exit 1
fi
if [ "$PORTED_FROM" != "$CORE_RENDER_SHA" ]; then
  echo "sync failed: core render() changed since the App.tsx port was checked." >&2
  echo "  PORTED_FROM: $PORTED_FROM" >&2
  echo "  core render: $CORE_RENDER_SHA" >&2
  if [ -f "$DEST/analysis_chart.py" ]; then
    echo "render diff (previous synced copy -> core):" >&2
    python3 - "$DEST/analysis_chart.py" "$CORE/analysis_chart.py" <<'EOF' >&2 || true
import ast, difflib, sys
def render(path):
    src = open(path).read()
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name == "render":
            return ast.get_source_segment(src, node).splitlines()
    return []
diff = difflib.unified_diff(render(sys.argv[1]), render(sys.argv[2]),
                            "synced render()", "core render()", lineterm="")
print("\n".join(diff))
EOF
  fi
  echo "Port/review the render change in client/src/App.tsx, update PORTED_FROM to $CORE_RENDER_SHA, rerun." >&2
  exit 1
fi
echo "port stamp ok: App.tsx checked against core render() $CORE_RENDER_SHA"

# render() reads vendor/lightweight-charts-4.2.0.standalone.js
# relative to analysis_chart.py, so the synced copy needs it too.
# Obsolete pre-reorg library locations (top-level standalone files)
# are removed so only vendor/ remains.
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
