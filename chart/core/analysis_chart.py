#!/usr/bin/env python3
"""Analysis chart engine: the one source of chart calculations.

Catalog/search, candles, live tick, FVG/trendlines/open levels,
dataset/payload/history, RSI warmup, and the TPT setup overlay
payload. Timeframes: 30m 1h 4h 1d 1w (Bitunix spot). The UI is
App.tsx + client modules (chart/app/space/client/src/), the one
UI source shared byte-identical by template, Space, and hosted
(chart/docs/adr/render-removal.md); there is no standalone HTML
render or CLI page. User files live under $TPT_HOME/chart
(ADR-0025/0026; never chart/data in the repo).
"""
import json, sys, urllib.request, os, re, time
THEME=json.load(open(os.path.join(os.path.dirname(__file__),'theme.json')))
def rgba(name):
    c=THEME[name];h=c['hex'].lstrip('#')
    r,g,b=(int(h[i:i+2],16) for i in (0,2,4))
    return f"rgba({r},{g},{b},{c['opacity']})"
INTERVALS = {"30m":"30","1h":"60","4h":"240","1d":"D","1w":"W"}
# Hard-coded ticker Favorites (TradingView-style pane). Core owns
# this list; the client consumes it via watchlist() and never
# re-declares it. Favorites stay pinned above catalog search.
FAVORITES=['BTCUSDT','ETHUSDT','LTCUSDT','XRPUSDT','MES1!']
def watchlist(user=None):
    """One user's watchlist symbols. Stub until W1 saves real
    lists: every user gets the starting five. user is accepted
    now so callers are already per-user shaped."""
    return list(FAVORITES)
# All Bitunix tickers (Tony Dec 20 2026: support every ticker,
# changes in core when possible). The catalog merges futures OPEN
# pairs (fapi trading_pairs, 811 verified Dec 20 2026) with spot
# open pairs (coin_pair/list, 503, all USDT) into ~895 symbols.
# The chart feed is spot, so spot quotePrecision wins where both
# exist (127 pairs differ); futures-only symbols (392, incl. all
# USDC/USD quotes and the 1000x memes) are listed honestly with a
# futures-only badge and load into the no-spot-candles error,
# never a fake chart. Cache is $TPT_HOME/chart/catalog.json,
# regenerable like cache.db (never mirrored), 24h TTL; a failed
# refresh serves the stale cache labeled stale, and a partial
# fetch (one venue down) never overwrites a fuller cache.
CATALOG_TTL=86400
_SYMBOL_RE=re.compile(r'^[A-Z0-9]{2,20}$')
def _get_json(url):
    # Mirror of lib/instrument.py http_get_json (Dec 23, 2026):
    # gzip+Accept vs Cloudflare identity-encoding drops, salvage
    # complete JSON from IncompleteRead, retry CF challenge 403,
    # shared 2/4/8 rungs; other HTTP/bad payload never retry.
    import gzip,http.client,urllib.error
    def decode(body,enc=None):
        if enc and 'gzip' in enc.lower(): body=gzip.decompress(body)
        return json.loads(body)
    def salvage(partial):
        try: return json.loads(partial)
        except Exception: return decode(partial,'gzip')
    def challenge(e):
        if e.code!=403: return False
        h=e.headers or {}
        if ('cloudflare' in str(h.get('Server','')).lower() or h.get('CF-RAY')) and 'html' in str(h.get('Content-Type','')).lower(): return True
        try: body=(e.read() or b'')[:8192].lower()
        except Exception: body=b''
        return b'just a moment' in body or b'challenge-platform' in body
    for attempt,delay in enumerate((2,4,8,None),1):
        req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json','Accept-Encoding':'gzip'})
        try:
            with urllib.request.urlopen(req,timeout=15) as r:
                h=getattr(r,'headers',None) or {}
                return decode(r.read(),h.get('Content-Encoding'))
        except http.client.IncompleteRead as e:
            try: return salvage(e.partial)
            except Exception: err=e
            if delay is None: raise RuntimeError(f'{err} (after {attempt} attempts)') from err
            time.sleep(delay)
        except urllib.error.HTTPError as e:
            if not challenge(e): raise
            if delay is None: raise RuntimeError(f'{e} (after {attempt} attempts)') from e
            time.sleep(delay)
        except (http.client.RemoteDisconnected,ConnectionResetError,urllib.error.URLError) as e:
            if delay is None: raise RuntimeError(f'{e} (after {attempt} attempts)') from e
            time.sleep(delay)
def _chart_dir():
    # $TPT_HOME/chart via chart_store (which delegates to
    # lib/paths.py in the repo). Fallback mirrors the same
    # env-or-generic-default semantics for a synced Space copy;
    # no deployment-path guard (ADR-0026).
    try:
        import chart_store
        return chart_store.chart_dir()
    except Exception:
        home=(os.environ.get('TPT_HOME') or '').strip()
        return os.path.join(
            os.path.abspath(os.path.expanduser(home or '~/tpt_user_files')),
            'chart')
def _catalog_path():
    return os.path.join(_chart_dir(),'catalog.json')
def _precision(v):
    try: return max(0,min(12,int(v)))
    except (TypeError,ValueError): return 2
def fetch_catalog():
    """Live merge of both Bitunix catalogs. Returns (entries,
    error): error names the venue that failed when only one
    answered; raises when neither did or both came back empty."""
    entries={};errors=[]
    try:
        d=_get_json('https://fapi.bitunix.com/api/v1/futures/market/trading_pairs')
        for r in d.get('data') or []:
            if r.get('symbolStatus')!='OPEN': continue
            sym=str(r.get('symbol') or '').upper()
            if not _SYMBOL_RE.match(sym): continue
            entries[sym]={'symbol':sym,'base':str(r.get('base') or sym),
                'quote':str(r.get('quote') or ''),'name':None,
                'precision':_precision(r.get('quotePrecision')),
                'spot':False,'futures':True}
    except Exception as e: errors.append(f'futures catalog: {e}')
    try:
        d=_get_json('https://openapi.bitunix.com/api/spot/v1/common/coin_pair/list')
        for r in d.get('data') or []:
            if r.get('isOpen')!=1: continue
            sym=str(r.get('symbol') or '').upper()
            if not _SYMBOL_RE.match(sym): continue
            e=entries.get(sym)
            if e is None:
                e={'symbol':sym,'base':sym,'quote':'','name':None,
                   'precision':2,'spot':False,'futures':False}
                entries[sym]=e
            e['spot']=True
            e['precision']=_precision(r.get('quotePrecision'))
            e['name']=r.get('fullName') or e['name']
            e['base']=str(r.get('base') or e['base'])
            e['quote']=str(r.get('quote') or e['quote'])
    except Exception as e: errors.append(f'spot catalog: {e}')
    if not entries:
        raise ValueError('could not load the Bitunix ticker catalog ('
                         +'; '.join(errors)+')')
    return (sorted(entries.values(),key=lambda e:e['symbol']),
            '; '.join(errors) or None)
def _read_catalog_cache(path):
    try:
        d=json.load(open(path))
        if isinstance(d.get('entries'),list) and d['entries']: return d
    except Exception: pass
    return None
def catalog(force=False,path=None):
    """Cached catalog: fresh cache serves as-is; stale/missing
    refetches; fetch failure serves the stale cache labeled, or
    raises when no cache exists yet."""
    path=path or _catalog_path()
    cached=_read_catalog_cache(path)
    now=time.time()
    def wrap(entries,as_of,stale,error):
        return {'entries':entries,'favorites':FAVORITES,'asOf':as_of,
                'stale':stale,'error':error,'count':len(entries)}
    if cached and not force and now-cached.get('fetchedAt',0)<CATALOG_TTL:
        return wrap(cached['entries'],cached.get('asOf'),False,None)
    try:
        entries,error=fetch_catalog()
    except Exception as e:
        if cached:
            return wrap(cached['entries'],cached.get('asOf'),True,str(e))
        raise
    if error and cached:
        # Partial fetch never replaces a fuller cache.
        return wrap(cached['entries'],cached.get('asOf'),True,error)
    import datetime
    as_of=datetime.datetime.fromtimestamp(
        now,datetime.timezone.utc).isoformat().replace('+00:00','Z')
    if not error:
        try:
            os.makedirs(os.path.dirname(path),exist_ok=True)
            tmp=path+'.tmp'
            json.dump({'fetchedAt':now,'asOf':as_of,'entries':entries},
                      open(tmp,'w'))
            os.replace(tmp,path)
        except Exception: pass  # regenerable; write failure never fails search
    return wrap(entries,as_of,bool(error),error)
def _favorite_entry(sym,by_symbol):
    e=by_symbol.get(sym)
    if e: return {**e,'favorite':True}
    # MES1! is a CME future, not a Bitunix pair; it stays a
    # pinned favorite and loads into the honest no-candles state.
    return {'symbol':sym,'base':sym,'quote':'',
            'name':'Micro E-mini S&P 500' if sym=='MES1!' else None,
            'precision':2,'spot':False,'futures':False,'favorite':True}
def search_catalog(query,limit=50,cat=None):
    """Ticker search, core-owned ranking: matching Favorites
    first (Tony Dec 24 2026: "b" is BTCUSDT, not BUSDT), then
    exact symbol (or bare base + USDT), exact base, base/symbol
    prefix, name word prefix, then contains. Spot before
    futures-only, USDT before USDC/USD. Empty query is the
    pinned Favorites list."""
    cat=cat or catalog()
    entries=cat['entries']
    by={e['symbol']:e for e in entries}
    meta={k:cat[k] for k in ('asOf','stale','error','count')}
    q=re.sub(r'[\s/_-]','',str(query or '').upper())
    if not q:
        results=[_favorite_entry(f,by) for f in FAVORITES]
        return {'results':results,'total':len(results),
                'favorites':FAVORITES,**meta}
    def tier(e):
        sym=e['symbol'];base=e['base'].upper()
        name=(e.get('name') or '').upper()
        if q==sym or q+'USDT'==sym: return 0
        if q==base: return 1
        if base.startswith(q): return 2
        if sym.startswith(q): return 3
        if name.startswith(q) or any(w.startswith(q) for w in name.split()):
            return 4
        if q in base: return 5
        if q in sym: return 6
        if q in name: return 7
        return None
    quote_rank={'USDT':0,'USDC':1,'USD':2}
    scored=[]
    pool=list(entries)+[_favorite_entry(f,by) for f in FAVORITES
                         if f not in by]
    for e in pool:
        t=tier(e)
        if t is None: continue
        scored.append((0 if e['symbol'] in FAVORITES else 1,t,
                       0 if e['spot'] else 1,
                       quote_rank.get(e['quote'],3),
                       len(e['symbol']),e['symbol'],e))
    scored.sort(key=lambda s:s[:6])
    results=[{**s[6],'favorite':s[6]['symbol'] in FAVORITES}
             for s in scored[:limit]]
    return {'results':results,'total':len(scored),
            'favorites':FAVORITES,**meta}
def derive_precision(price):
    """Fallback decimals from price magnitude when the catalog
    has no entry (or is unreachable): tiny prices keep enough
    decimals to read (PEPE ~0.000004 -> 9), majors stay 2."""
    import math
    if not price or price<=0: return 2
    return max(2,min(10,math.ceil(-math.log10(price))+3))
def price_precision(symbol,price=None,cat=None):
    try:
        cat=cat or catalog()
        for e in cat['entries']:
            if e['symbol']==symbol: return e['precision']
    except Exception: pass
    return derive_precision(price)
def fmt_price(price,precision):
    return f"{price:.{precision}f}"
def candle_epoch(row):
    t=row['time']
    if isinstance(t,str):
        return int(__import__('datetime').datetime.fromisoformat(t).replace(
            tzinfo=__import__('datetime').timezone.utc).timestamp())
    return int(t)
def candles(symbol, tf, limit, end_time=None, allow_empty=False):
    # Bitunix spot history paginates backward with endTime
    # (seconds, open interval): the bar opening at endTime is
    # excluded, so endTime=oldest loaded epoch returns the
    # chunk immediately before it (chunked prepend, Dec 21).
    u=(f"https://openapi.bitunix.com/api/spot/v1/market/kline/history"
       f"?symbol={symbol}&interval={INTERVALS[tf]}&limit={limit}")
    if end_time is not None:
        u+=f"&endTime={int(end_time)}"
    d=_get_json(u)
    if not d.get('data'):
        if allow_empty: return []
        raise ValueError(f'no candles for {symbol} on Bitunix spot yet')
    rows=[]
    for r in reversed(d['data']):
        t=r['ts'][:10] if tf in ('1d','1w') else int(__import__('datetime').datetime.fromisoformat(r['ts'].replace('Z','+00:00')).timestamp())
        rows.append({"time":t,"open":float(r['open']),"high":float(r['high']),
                     "low":float(r['low']),"close":float(r['close'])})
    return rows
def last_price(symbol):
    # Minimal live update (Tony Dec 20 2026: 5s candles, only the
    # minimal data needed). Spot history is closed bars only, so
    # the forming candle's close cannot come from candles(); this
    # endpoint returns just the last trade price (61 bytes vs
    # ~39KB for the full 180+100 bar dataset fetch). Via
    # _get_json (Epic 4 W4): gzip + salvage + Cloudflare retry;
    # the bare urlopen dropped valid symbols to null. live_tick
    # shares this path; its client backs off on a slow tick.
    u=f"https://openapi.bitunix.com/api/spot/v1/market/last_price?symbol={symbol}"
    d=_get_json(u)
    try:
        p=float(d.get('data'))
    except (TypeError,ValueError):
        raise ValueError(f'no last price for {symbol} on Bitunix spot yet')
    if p<=0:
        raise ValueError(f'no last price for {symbol} on Bitunix spot yet')
    return p
def prices(symbols,fetch=None,max_workers=5,timeout=10):
    """{symbol: last price or None} for many symbols in one
    process: a few fetches at a time, one overall deadline.
    A failed/unknown/futures-only symbol is None and never blocks
    the rest; a non-Bitunix format (MES1!) is None without a
    fetch. fetch is injectable for tests. A fetch still running
    at the deadline is abandoned, not killed, and Python joins
    its thread at exit: a one-shot caller must os._exit."""
    import math
    from concurrent.futures import ThreadPoolExecutor,wait
    fetch=fetch or last_price
    out=dict.fromkeys(symbols)
    work=[s for s in out if _SYMBOL_RE.match(s)]
    pool=ThreadPoolExecutor(max_workers=min(max_workers,len(work)) or 1)
    t0=time.monotonic()
    def run(syms,deadline):
        failed=[]
        futures={pool.submit(fetch,s):s for s in syms}
        for f in wait(futures,timeout=max(0,deadline-time.monotonic())).done:
            try: p=float(f.result())
            except Exception: failed.append(futures[f]);continue
            if math.isfinite(p) and p>0: out[futures[f]]=p
            elif p!=p or p<=0: pass  # answered, just no price: no retry
        return failed
    try:
        # One retry pass for dropped fetches (Epic 4 W4: Bitunix
        # drops single-attempt last_price for valid symbols),
        # only while >0.5s of the deadline remains.
        failed=run(work,t0+timeout)
        if failed and t0+timeout-time.monotonic()>0.5:
            run(failed,t0+timeout)
    finally:
        pool.shutdown(wait=False,cancel_futures=True)
    return out
def live_tick(symbol,reconcile=False):
    """One 1s tick: last price only. reconcile (once per 30m close)
    adds the latest closed 30m bar (1 bar, not 100) so the live
    candle's high/low stay exact at the old 30m cadence instead of
    only tick-sampled. Computed lines never move on a tick: FVG /
    trends / opens decide on closed candles, so they refresh only
    when a bar closes (full dataset fetch)."""
    tick={'price':last_price(symbol),'sub':None}
    if reconcile:
        sub=candles(symbol,'30m',1)
        if sub: tick['sub']=sub[-1]
    return tick
def with_live(symbol,tf,rows):
    """Append forming live candle aggregated from 30m bars.
    Spot history returns closed bars only."""
    import datetime
    secs={"30m":1800,"1h":3600,"4h":14400,"1d":86400,"1w":604800}[tf]
    now=datetime.datetime.now(datetime.timezone.utc).timestamp()
    start=int(now//secs*secs)
    last=rows[-1]['time']
    if isinstance(last,str):
        last=int(datetime.datetime.fromisoformat(last).replace(tzinfo=datetime.timezone.utc).timestamp())
    if start<=last: return rows
    # Switch speed (Dec 21 2026): only the 30m bars since the
    # period opened aggregate into the live candle (30m:1,
    # 1h:2, 4h:8, 1d:48), so fetch elapsed+2 instead of a
    # fixed 100. Capped at the old 100: a late-week 1w live
    # candle still aggregates the last 100 sub-bars exactly
    # as before (chunked weekly fetch is a separate call).
    limit=min(100,int((now-start)//1800)+2)
    sub=[r for r in candles(symbol,'30m',limit) if r['time']>=start]
    if not sub:
        # Forming 30m bar absent from history first 30m of period.
        # Synthesize from last closed close until sub bars arrive.
        c=rows[-1]['close']
        sub=[{"open":c,"high":c,"low":c,"close":c}]
    live={"time":start if tf not in ('1d','1w') else datetime.datetime.fromtimestamp(start,datetime.timezone.utc).date().isoformat(),
          "open":sub[0]['open'],"high":max(r['high'] for r in sub),
          "low":min(r['low'] for r in sub),"close":sub[-1]['close']}
    return rows+[live]
def fvgs(rows,closed=None):
    """3-candle FVGs. Box starts at candle 1 but only shows once candle 3
    completes (Tony Dec 17); static chart = all complete, extends to current bar.
    Mitigation = close through far edge (LuxAlgo rule, kept).
    Mitigated boxes stay 5 more bars, very light, then drop."""
    n=closed if closed is not None else len(rows)
    out=[]
    for i in range(2,n):
        a,c=rows[i-2],rows[i]
        bull=c['low']>a['high'] and rows[i-1]['close']>a['high']
        bear=c['high']<a['low'] and rows[i-1]['close']<a['low']
        if not (bull or bear): continue
        lo,hi=(a['high'],c['low']) if bull else (c['high'],a['low'])
        mit=None
        for j in range(i+1,n):
            if (bull and rows[j]['close']<lo) or (bear and rows[j]['close']>hi):
                mit=j;break
        if mit is not None and n-1-mit>5: continue
        end=rows[min(mit+5,n-1)]['time'] if mit is not None else rows[-1]['time']
        out.append({"start":a['time'],"end":end,"lo":lo,"hi":hi,
                    "bull":bull,"mitigated":mit is not None})
    return out
def trendlines(rows,closed=None):
    """Nearby candidate trend lines: unwicked anchor pairs on
    highs (down) / lows (up), >=2 near-touches, current value
    within 35% of price. Recently broken lines (close crossed
    within last 5 bars) included flagged broken, drawn faded.
    Last candle never an anchor.

    Perf (Dec 20 2026, audit batch 3): same candidates, same
    ranking, ~10-30x faster (300ms -> ~25ms at 181 bars,
    verified identical output on BTC/ETH/LTC/XRP x 5 TFs).
    The 35%-of-price test runs before the per-bar scan (it
    depends only on the anchor pair), the scan breaks at the
    break bar (touches/invalidation freeze there by the rules
    below, so later bars cannot change the candidate), and
    the line level walks multiplicatively from the anchor
    instead of exp() per bar. Still O(pairs x bars) worst
    case; the prunes are what cut the constant."""
    import math
    n=len(rows);price=rows[-1]['close'];out=[]
    last_anchor=(closed-1) if closed else n-1
    closes=[r['close'] for r in rows]
    for kind in ('high','low'):
        vals=[r[kind] for r in rows]
        logs=[math.log(v) for v in vals]
        high=kind=='high';best=[]
        for i in range(n-5):
            p1=vals[i];lp1=logs[i]
            for j in range(i+3,last_anchor+1):
                slope=(logs[j]-lp1)/(j-i)
                if high:
                    if slope>=-0.0005: continue
                elif slope<=0.0005: continue
                cur=math.exp(lp1+slope*(n-1-i))
                if abs(cur/price-1)>0.35: continue
                touches=0;broken=None;invalidated=None
                step=math.exp(slope);lv=p1
                for k in range(i,n-1):  # break only on a closed candle, never live
                    if k>i: lv*=step
                    c=closes[k]
                    if (high and c>lv) or (not high and c<lv):
                        broken=k;break
                    if invalidated is None:
                        v=vals[k]
                        if (high and v>lv*1.001) or (not high and v<lv*0.999):
                            invalidated=k
                        elif abs(v/lv-1)<0.003:
                            touches+=1
                if touches<2: continue
                if broken is not None and n-1-broken>5: continue
                if invalidated is not None and n-1-invalidated>5: continue
                best.append((touches,-abs(cur/price-1),i,j,cur,broken,invalidated))
        best.sort(key=lambda b:(b[5] is not None or b[6] is not None,-(b[5] or 0),-((b[5] or b[3])-b[2]),-b[0],b[1]));seen=[];broken_count=0;live_count=0;inv_count=0
        for t,_,i,j,cur,broken,invalidated in best:
            if any(abs(cur/c-1)<0.005 for c in seen): continue
            if broken is not None:
                broken_count+=1
                if broken_count>3: continue
            elif invalidated is not None:
                inv_count+=1
                if inv_count>2: continue
            else:
                live_count+=1
                if live_count>3: continue
            seen.append(cur)
            out.append({"kind":kind,"touches":t,"broken":broken is not None,"invalidated":invalidated is not None,
                "x1":rows[i]['time'],"y1":rows[i][kind],
                "x2":rows[-1]['time'],"y2":cur,
                "slope":(math.log(rows[j][kind])-math.log(rows[i][kind]))/(j-i)})
            if len(seen)>=7: break
    return out
def closed_count(tf,rows):
    import datetime
    secs={"30m":1800,"1h":3600,"4h":14400,"1d":86400,"1w":604800}[tf]
    now=datetime.datetime.now(datetime.timezone.utc).timestamp()
    cnt=0
    for r in rows:
        t=r['time']
        if isinstance(t,str):
            t=datetime.datetime.fromisoformat(t).replace(tzinfo=datetime.timezone.utc).timestamp()
        if t+secs<=now: cnt+=1
    return cnt
LINE_COLORS={t:rgba('line_'+t) for t in ('30m','1h','4h','1d','1w')}
def open_levels(rows):
    """Ticks at opens of large-bodied/engulfing candles still
    defended (no later closed close through the open; the
    live last bar never undefends). Identity is `start`
    epoch: `idx` is only the index in this row set and goes
    stale across history prepend / base refetch merges, so
    painters resolve by start, never by a carried idx.
    All defended opens over the loaded rows return (no
    latest-12 cap): with chunked history prepend a cap made
    older opens vanish/flap as chunks landed. Suffix min/max
    of closed closes keeps this O(n) at the history cap."""
    n=len(rows)
    if n<2: return []
    suf_min=[float('inf')]*(n+1);suf_max=[float('-inf')]*(n+1)
    for j in range(n-2,-1,-1):
        c=rows[j]['close']
        suf_min[j]=min(c,suf_min[j+1]);suf_max[j]=max(c,suf_max[j+1])
    out=[]
    for i,r in enumerate(rows[:-1]):
        body=abs(r['close']/r['open']-1)
        engulf=i>0 and ((r['close']>r['open'] and r['close']>rows[i-1]['open'] and r['open']<=rows[i-1]['close'])
            or (r['close']<r['open'] and r['close']<rows[i-1]['open'] and r['open']>=rows[i-1]['close']))
        if body<0.025 and not engulf: continue
        bull=r['close']>=r['open']
        if bull and suf_min[i+1]<r['open']: continue
        if not bull and suf_max[i+1]>r['open']: continue
        out.append({"start":r['time'],"idx":i,"price":r['open'],"bull":bull})
    return out
# Lazy indicators (Tony Dec 20 2026): only selected groups
# compute. Server groups are fvg/trends/opens; midpoints are
# client-computed from the same bars (core JS + Space perf.ts)
# and likewise compute only when selected. Sub-toggles share
# their group (FVG invalidated is a paint subset of fvg;
# broken/invalidated trends are paint subsets of trends), so
# selecting any sub-toggle selects the group once.
INDICATOR_GROUPS=('fvg','trends','opens')
# Trends off by default (Tony Dec 21 2026): trendlines are
# the expensive group and deep-history prepend makes that
# cost recur per chunk, so the default selection is the
# cheap groups; trends compute only when explicitly on.
DEFAULT_INDICATOR_GROUPS=('fvg','opens')
# Chunked history prepend (Tony Dec 21 2026): initial load
# stays 180 bars; panning near the left edge fetches older
# 180-bar chunks up to a hard cap, then stops. Trend
# candidates compute over the latest window only (their
# pair scan is quadratic; 540 bars ~167ms synthetic vs
# seconds at the cap), debounced client-side per chunk.
HISTORY_CHUNK_BARS=180
HISTORY_MAX_BARS=1980
HISTORY_EDGE_BARS=30
TREND_COMPUTE_WINDOW=540
TOGGLE_GROUPS={'fvg':'fvg','fvgInvalidated':'fvg',
    'activeTrends':'trends','brokenTrends':'trends',
    'invalidatedTrends':'trends','opens':'opens'}
def normalize_indicators(indicators):
    """Selected server indicator groups, canonical order.
    None = defaults (fvg+opens, trends off); a dict is a
    toggle set; an
    iterable names groups. Unknown names fail loud, never
    silently compute everything or nothing."""
    if indicators is None: return DEFAULT_INDICATOR_GROUPS
    if isinstance(indicators,dict):
        return tuple(g for g in INDICATOR_GROUPS if any(
            indicators.get(t) for t,grp in TOGGLE_GROUPS.items()
            if grp==g))
    selected=tuple(dict.fromkeys(indicators))
    unknown=[g for g in selected if g not in INDICATOR_GROUPS]
    if unknown:
        raise ValueError('unknown indicator group(s): '+
            ', '.join(map(str,unknown)))
    return tuple(g for g in INDICATOR_GROUPS if g in selected)
def bar_key(tf,rows,closed=None):
    """Cache identity of the closed-bar set indicators decide
    on: count + last closed time + OHLC fingerprint, so a new
    bar (or a revised closed bar) invalidates, while the live
    bar ticking inside the period does not."""
    import datetime, hashlib
    from array import array
    if closed is None: closed=closed_count(tf,rows)
    closed_rows=rows[:closed]
    flat=array('d')
    for r in closed_rows:
        t=r['time']
        if isinstance(t,str):
            t=datetime.datetime.fromisoformat(t).replace(
                tzinfo=datetime.timezone.utc).timestamp()
        flat.extend((float(t),r['open'],r['high'],r['low'],
                     r['close']))
    digest=hashlib.sha256(flat.tobytes()).hexdigest()[:16]
    last=closed_rows[-1]['time'] if closed_rows else None
    return f"{closed}:{last}:{digest}"
class IndicatorCache:
    """Bounded per-process indicator cache keyed
    (symbol, timeframe, bar_key, group). A toggle-on for a
    group already computed this bar is a hit; a new bar is a
    different key, so stale groups are never served as fresh.
    The Space persists the same keying in its dataset cache
    payload (computedIndicators + barKey); this class is the
    core-side contract and serves repeat calls."""
    def __init__(self,max_entries=256):
        from collections import OrderedDict
        self.max_entries=max_entries
        self._entries=OrderedDict()
        self.hits=0;self.misses=0;self.computations=0
    def get_or_compute(self,symbol,tf,key,group,compute):
        cache_key=(symbol,tf,key,group)
        if cache_key in self._entries:
            self.hits+=1
            self._entries.move_to_end(cache_key)
            return self._entries[cache_key]
        self.misses+=1;self.computations+=1
        value=compute()
        self._entries[cache_key]=value
        while len(self._entries)>self.max_entries:
            self._entries.popitem(last=False)
        return value
    def __len__(self): return len(self._entries)
def dataset(tf,rows,indicators=None,symbol='',cache=None):
    """One timeframe's chart dataset. Single construction site:
    every client surface consumes this, so no payload logic
    is mirrored outside core. Only selected indicator
    groups compute; unselected groups ship empty and are named
    absent from computedIndicators, never computed-then-hidden."""
    selected=normalize_indicators(indicators)
    closed=closed_count(tf,rows)
    key=bar_key(tf,rows,closed)
    trend_rows=rows[-TREND_COMPUTE_WINDOW:]
    trend_closed=max(0,closed-(len(rows)-len(trend_rows)))
    compute={
        'fvg':lambda:fvgs(rows,closed),
        'trends':lambda:trendlines(trend_rows,trend_closed),
        'opens':lambda:open_levels(rows),
    }
    values={}
    for group in INDICATOR_GROUPS:
        if group not in selected:
            values[group]=[]
        elif cache is not None:
            values[group]=cache.get_or_compute(
                symbol,tf,key,group,compute[group])
        else:
            values[group]=compute[group]()
    return {"data":rows,"fvg":values['fvg'],
        "lines":values['trends'],"opens":values['opens'],
        "computedIndicators":list(selected),"barKey":key,
        "color":LINE_COLORS.get(tf,rgba('line_1d'))}
def chart_payload(symbol,tf,limit,indicators=None,cache=None):
    """One chart load for the Space: dataset + theme + price
    precision, all core-owned. Shared across users, so never a
    per-user list (see watchlist()). A futures-only symbol
    fails honestly by name instead of a generic no-candles."""
    try:
        rows=with_live(symbol,tf,candles(symbol,tf,limit))
    except ValueError:
        e=None
        try:
            e=next((x for x in catalog()['entries']
                    if x['symbol']==symbol),None)
        except Exception: pass
        if e and e['futures'] and not e['spot']:
            raise ValueError(
                f"{symbol} trades on Bitunix futures, but has no "
                "Bitunix spot candles yet, so the chart can't load it.")
        raise
    return {'dataset':dataset(tf,rows,indicators,symbol,cache),'theme':THEME,
            'precision':price_precision(symbol,rows[-1]['close'])}
def merge_history_rows(existing,older,max_rows=HISTORY_MAX_BARS):
    """Prepend an older chunk: dedupe by bar epoch (the
    already-loaded row wins, so the live/revised bar never
    regresses), sort ascending, cap at max_rows keeping the
    newest bars. Returns (rows, added) where added is the
    net new bar count the client shifts its range by."""
    by_epoch={}
    for row in older: by_epoch[candle_epoch(row)]=row
    for row in existing: by_epoch[candle_epoch(row)]=row
    rows=[by_epoch[e] for e in sorted(by_epoch)]
    if len(rows)>max_rows: rows=rows[-max_rows:]
    return rows,max(0,len(rows)-len(existing))
def history_payload(symbol,tf,before,existing_rows,indicators=None,
                    limit=HISTORY_CHUNK_BARS,cache=None):
    """One older-history chunk for the Space: fetch bars
    opening before `before` (oldest loaded epoch), merge
    with the loaded rows, and compute only the selected
    indicator groups over the merged set (no seam). At the
    cap or with no older bars this returns the loaded set
    labeled capped/exhausted instead of fetching. Like
    chart_payload, carries no per-user list."""
    if not existing_rows:
        raise ValueError('history prepend needs loaded rows')
    before=int(before)
    loaded=len(existing_rows)
    capped=loaded>=HISTORY_MAX_BARS
    older=[]
    if not capped:
        take=max(1,min(int(limit),HISTORY_MAX_BARS-loaded))
        older=candles(symbol,tf,take,end_time=before,
                      allow_empty=True)
    rows,added=merge_history_rows(existing_rows,older)
    return {'dataset':dataset(tf,rows,indicators,symbol,cache),
            'theme':THEME,
            'precision':price_precision(symbol,rows[-1]['close']),
            'history':{'added':added,'before':before,
                'oldestEpoch':candle_epoch(rows[0]),
                'loaded':len(rows),
                'exhausted':added==0 and not capped,
                'capped':capped or len(rows)>=HISTORY_MAX_BARS}}

# RSI warmup (Tony Dec 24 2026): Wilder smoothing only
# converges after a few hundred bars, so the client deep-fetches
# the closes older than the first drawn bar in the background.
RSI_WARMUP_BARS=500
def rsi_warmup(symbol,tf,rows,limit=RSI_WARMUP_BARS):
    """Closes older than rows[0], oldest first, up to limit."""
    closes=[];before=candle_epoch(rows[0])
    while len(closes)<limit:
        take=min(HISTORY_CHUNK_BARS,limit-len(closes))
        older=candles(symbol,tf,take,end_time=before,allow_empty=True)
        if not older or candle_epoch(older[0])>=before: break
        closes=[r['close'] for r in older]+closes
        before=candle_epoch(older[0])
    return closes
def tpt_overlay_payload(symbol,setups_root=None):
    """Automatic TPT setup overlay payload for the chart client.

    Reads active setup files under $TPT_HOME/setups (truth) and
    projects entry/TP/SL/exit geometry via lib/setup_overlay.py,
    the one extractor the Space mirror formatters also call. No
    size/margin/leverage/P&L crosses. A missing/unreadable home
    is labeled stale, never silently empty-as-fresh; the Space
    wrapper instead consumes its DB mirror (separate host fs)
    with ADR-0028 freshness metadata.
    """
    import datetime, glob
    home=(os.environ.get('TPT_HOME') or '').strip()
    root=setups_root or os.path.join(os.path.abspath(
        os.path.expanduser(home or '~/tpt_user_files')),'setups')
    label='STALE TPT setups unavailable'
    setups=[];unreadable=0
    try:
        repo=os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))))
        lib_dir=os.path.join(repo,'lib')
        if lib_dir not in sys.path: sys.path.insert(0,lib_dir)
        import setup_overlay
        if not os.path.isdir(root): raise ValueError(root)
        for venue in ('bitunix','ibkr'):
            for path in sorted(glob.glob(
                    os.path.join(root,venue,'*.json'))):
                try:
                    setup=json.load(open(path))
                    if not isinstance(setup,dict): raise ValueError
                except Exception:
                    unreadable+=1;continue
                if not setup_overlay.setup_matches_symbol(
                        setup,symbol): continue
                overlay=setup_overlay.overlay_for_setup(setup)
                if overlay is None: continue
                setups.append({'id':setup.get('id') or
                    os.path.splitext(os.path.basename(path))[0],
                    'overlay':overlay})
        stamp=datetime.datetime.now(
            datetime.timezone.utc).strftime('%H:%M UTC')
        label=('TPT setups as of '+stamp+
               (f' · {unreadable} unreadable' if unreadable else ''))
        return {'setups':setups,'stale':bool(unreadable),
                'label':label,'unreadable':unreadable}
    except Exception:
        return {'setups':[],'stale':True,'label':label,
                'unreadable':unreadable}
