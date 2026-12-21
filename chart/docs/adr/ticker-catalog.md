# Ticker catalog: all Bitunix tickers
Dec 20, 2026: Tony asked what supporting all Bitunix tickers
takes, then "changes should be done in core when possible.
Let's do it." Core owns catalog fetch/merge/cache/search/
precision (`catalog()`, `search_catalog()`, `price_precision()`
in analysis_chart.py); the Space stays thin (one search action,
pane renders core results, precision rides the chart payload).

Catalog = futures OPEN pairs (fapi trading_pairs, 811 verified
Dec 20, 2026) merged with spot open pairs (coin_pair/list, 503,
all USDT, carries fullName) = 895 symbols. Spot-only 84,
futures-only 392 (all USDC/USD quotes + 1000x memes).

Chart feed stays spot. Futures-only symbols are listed with a
"futures only" badge and load into an honest error naming the
missing spot candles; no futures-kline fallback (feed semantics
for setups stay BITUNIX spot). Revisit only if Tony picks it.

Precision: spot quotePrecision wins where both exist (127 pairs
differ from futures); futures precision otherwise; magnitude
derivation offline (PEPE ~0.000004 -> 9 derived, 10 catalog).
Every price label goes through fmtPrice (axis, cursor, OHLC,
TP/SL, line labels) and the series priceFormat carries
precision/minMove, so tiny prices never read 0.00.

Search ranking (core `search_catalog`, mirrored in render JS
for the static pane): exact symbol or bare base+USDT, exact
base, base/symbol prefix, name word prefix, contains. Favorites
pinned (empty query = Favorites, MES1! synthetic CME entry),
favorites first within a tier, spot before futures-only,
USDT before USDC/USD. Cap 50 results, total reported.

Cache: $TPT_HOME/chart/catalog.json, 24h TTL, regenerable like
cache.db (never mirrored host/VM). Failed refresh serves stale
labeled stale; partial fetch (one venue down, Bitunix 403s
intermittently) never overwrites a fuller cache; no cache +
both down raises honestly and the pane keeps Favorites.
