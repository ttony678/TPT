# Chart Space wrapper ships as chart/app template
Fresh-clone POC (Dec 20 2026) proved core bootstrap but the
rebuilt Space looked different: builder recreated wrapper chrome
from core/docs, make-setup pane missing. Wrapper UI shell, panes,
gestures, actions, sync bridges are code, not derivable spec.
Decision: package reference Space wrapper into chart/app/
template (space/ source, TEMPLATE.json manifest hashes +
PORTED_FROM, screenshots, template.py package|install|check).
Deployment paths become placeholders substituted at install;
package refuses secrets/unscrubbed paths (public repo).
server/src/core excluded: sync-core.sh recreates verbatim copy.
Core unchanged, one render source. Wrapper change lands live
Space first, re-package same PR; check gates PORTED_FROM vs core.
Bootstrap/brief point at template instead of rebuild-from-docs.
