#!/usr/bin/env python3
"""Generate a self-contained analysis chart HTML.

Usage: python3 chart/core/analysis_chart.py ETHUSDT [timeframe]
       [limit] [out.html]
Timeframes: 30m 1h 4h 1d 1w (Bitunix spot). Default output is
$TPT_HOME/chart/renders/<symbol>-<timeframe>.html (user files
outside the repo, ADR-0025/0026; never chart/data in the repo).
render() below is the one render source: the Chart Space JS is a
checked port of it (PORTED_FROM sha gate), never a second source.
Uses TradingView Lightweight Charts (Apache-2.0, vendored
beside this script, inlined into output; CDN is blocked in
the artifact panel). Log scale, midpoint dots on overlay
canvas (library point markers cull on scroll).
"""
import json, sys, urllib.request, os, re, time
THEME=json.load(open(os.path.join(os.path.dirname(__file__),'theme.json')))
def rgba(name):
    c=THEME[name];h=c['hex'].lstrip('#')
    r,g,b=(int(h[i:i+2],16) for i in (0,2,4))
    return f"rgba({r},{g},{b},{c['opacity']})"
INTERVALS = {"30m":"30","1h":"60","4h":"240","1d":"D","1w":"W"}
# Hard-coded ticker Favorites (TradingView-style pane). Core owns
# this list; render() and the Chart Space both consume it, neither
# re-declares it. Favorites stay pinned above catalog search.
FAVORITES=['BTCUSDT','ETHUSDT','LTCUSDT','XRPUSDT','MES1!']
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
def default_out_path(symbol,tf):
    return os.path.join(_chart_dir(),'renders',
                        f'{symbol.lower()}-{tf}.html')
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
    # ~39KB for the full 180+100 bar dataset fetch).
    u=f"https://openapi.bitunix.com/api/spot/v1/market/last_price?symbol={symbol}"
    req=urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'})
    d=json.load(urllib.request.urlopen(req,timeout=10))
    try:
        p=float(d.get('data'))
    except (TypeError,ValueError):
        raise ValueError(f'no last price for {symbol} on Bitunix spot yet')
    if p<=0:
        raise ValueError(f'no last price for {symbol} on Bitunix spot yet')
    return p
def live_tick(symbol,reconcile=False):
    """One 5s tick: last price only. reconcile (once per 30m close)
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
    core-side contract and serves render()/repeat calls."""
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
    render() and the Chart Space both consume this, so no payload
    logic is mirrored outside core. Only selected indicator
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
    """One chart load for the Space: dataset + theme + favorites
    + price precision, all core-owned. A futures-only symbol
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
            'favorites':FAVORITES,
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
    labeled capped/exhausted instead of fetching."""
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
            'theme':THEME,'favorites':FAVORITES,
            'precision':price_precision(symbol,rows[-1]['close']),
            'history':{'added':added,'before':before,
                'oldestEpoch':candle_epoch(rows[0]),
                'loaded':len(rows),
                'exhausted':added==0 and not capped,
                'capped':capped or len(rows)>=HISTORY_MAX_BARS}}

# RSI warmup for the static render (Tony Dec 24 2026): Wilder
# smoothing only converges after a few hundred bars. The Space
# deep-fetches in the background; a standalone file cannot fetch,
# so the CLI embeds the closes older than the first drawn bar.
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
    """Automatic TPT setup overlay for a static core render.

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
def render(symbol,tf,rows,datasets=None,catalog_entries=None,precision=None,tpt_overlay=None,indicators=None,rsi_warm=None):
    if precision is None:
        precision=derive_precision(rows[-1]['close'] if rows else None)
    if datasets is None: datasets={tf:rows}
    # Lazy indicators: a static render computes only the
    # selected server groups (default fvg+opens; trends
    # off by default, Tony Dec 21 2026).
    # Unselected server toggles render disabled, never a silent
    # empty paint; midpoints stay toggleable because the bars
    # are embedded and dots compute lazily in JS on selection.
    selected=normalize_indicators(indicators)
    cache=IndicatorCache()
    payload={t:dataset(t,r,selected,symbol,cache)
             for t,r in datasets.items()}
    def toggle_attrs(group,default_on):
        if group not in selected:
            return ' disabled title="Not computed in this render"'
        return ' checked' if default_on else ''
    tf_buttons=''.join(f'<button class="tfBtn" data-tf="{t}">{t}</button>' for t in datasets)
    lib=open(os.path.join(os.path.dirname(__file__),
        'vendor/lightweight-charts-4.2.0.standalone.js')).read()
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{symbol} {tf} analysis chart</title><script>{lib}</script>
<style>body{{margin:0;background:{THEME['background']['hex']};color:{THEME['text']['hex']};font-family:system-ui}}
#bar{{padding:10px 14px;font-size:14px;background:#0b0e14;border-bottom:1px solid #1e222d}}@media (prefers-reduced-motion: reduce){{#chart{{transition:none!important}}}}#chart{{height:calc(100vh - 96px - var(--rsiH));position:relative;z-index:2;cursor:crosshair;margin-left:48px;touch-action:none;-webkit-touch-callout:none;user-select:none;-webkit-user-select:none}}#tools{{position:absolute;left:0;top:124px;width:48px;display:flex;flex-direction:column;gap:6px;padding:8px 6px;z-index:10}}#tools button{{margin:0;padding:8px 0;display:flex;justify-content:center}}#tools button.active,.tfBtn.active{{background:rgba(0,230,118,.15);color:#00e676;box-shadow:inset 0 0 0 1px rgba(0,230,118,.5)}}#ctxMenu{{position:fixed;z-index:99;background:#131722;border:1px solid #2a2e39;border-radius:12px;padding:4px;display:none;box-shadow:0 12px 32px rgba(0,0,0,.55)}}#ctxMenu button{{margin:0;display:block;width:100%;text-align:left}}#ctxMakeSetup,#ctxDelete{{width:auto;padding:8px;justify-content:center}}#ctxResetView{{padding:8px 10px;white-space:nowrap}}#toCurrentBtn{{display:none;position:absolute;right:86px;bottom:34px;z-index:8;margin:0;width:44px;height:32px;padding:0;border:1px solid #363a45;border-radius:999px;background:rgba(30,34,45,.95);color:#d1d4dc;line-height:0;box-shadow:0 4px 14px rgba(0,0,0,.5);align-items:center;justify-content:center}}#toCurrentBtn:hover{{background:#2a2e39}}body.m #toCurrentBtn{{height:40px}}
body.m{{height:100dvh;overflow:hidden;overscroll-behavior:none}}
body.m #ohlc{{box-sizing:border-box;position:fixed;top:0;left:0;right:0;height:22px;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;z-index:20;padding:4px 8px}}
body.m #ohlc{{background:#0b0e14;border-bottom:1px solid #1e222d}}body.m #chart{{position:fixed;top:22px;left:0;right:0;margin-left:0;height:auto;bottom:calc(57px + env(safe-area-inset-bottom) + var(--rsiH))}}
body.m #bar{{position:fixed;bottom:0;left:0;right:0;display:flex;align-items:center;gap:2px;padding:6px;padding-bottom:calc(6px + env(safe-area-inset-bottom));z-index:20;overflow:hidden;background:#0b0e14;border-top:1px solid #1e222d}}
body.m #tools{{position:static;flex-direction:row;width:auto;padding:0;flex:4;display:flex;gap:2px}}body.m #tools button{{flex:1}}
body.m #inds{{display:none}}body.m #inds.open{{display:block;position:fixed;bottom:calc(65px + env(safe-area-inset-bottom));left:8px;right:8px;background:#131722;border:1px solid #2a2e39;padding:8px;border-radius:16px;z-index:30;box-shadow:0 12px 32px rgba(0,0,0,.55)}}
body.m button{{min-width:0;min-height:44px;margin-left:0;flex:1}}body.m .tfBtn{{flex:.78;font-size:11px;padding:4px 0}}body.m #indsBtn{{flex:1;display:flex;align-items:center;justify-content:center}}
body.m #tickerSearch{{flex:1.7;min-width:0;width:auto!important;background:transparent!important;border:0!important;padding:4px 2px!important;font-size:15px;text-align:center}}body.m #bar button{{padding:4px 2px}}body.m #tickerInput{{font-size:16px}}body.m #bar span{{display:none}}body.m #inds label{{display:block;padding:10px 0}}
button{{background:transparent;color:{THEME['text']['hex']};border:0;border-radius:8px;padding:4px 10px;margin-left:6px;cursor:pointer}}button:hover{{background:#1e222d}}button:active{{background:#2a2e39}}input[type=checkbox]{{accent-color:#00e676}}
/* Pick exit ray on chart (Tony Dec 18 2026): setup pane collapses
   to a small horizontal context bar; bar/tools/OHLC hide so the
   limited UI is obvious, chart takes the whole screen. */
body.pickExit #bar,body.pickExit #tools,body.pickExit #ohlc{{display:none}}
body.pickExit #chart{{margin-left:0;height:100dvh}}
/* RSI lower pane (Tony Dec 24 2026, ADR rsi-pane): a quarter of
   the chart area, a 28px strip when collapsed, 0 when off. */
body{{--rsiH:0px}}
body.rsi{{--rsiH:calc((100vh - 96px)*.25)}}
body.m.rsi{{--rsiH:calc((100dvh - 79px - env(safe-area-inset-bottom))*.25)}}
body.rsi.rsiCollapsed{{--rsiH:28px}}
#rsiPane{{display:none;position:relative;z-index:2;box-sizing:border-box;height:var(--rsiH);margin-left:48px;border-top:1px solid #1e222d;overflow:hidden;cursor:crosshair;touch-action:none;-webkit-touch-callout:none;user-select:none;-webkit-user-select:none}}
body.m #rsiPane{{position:fixed;left:0;right:0;margin-left:0;bottom:calc(57px + env(safe-area-inset-bottom))}}
body.rsi #rsiPane{{display:block}}
body.pickExit #rsiPane{{display:none}}
#rsiCanvas{{position:absolute;left:0;top:0;pointer-events:none}}
body.rsiCollapsed #rsiCanvas{{display:none}}
#rsiFold{{position:absolute;left:0;top:0;z-index:1;margin:0;padding:0;width:44px;height:27px;min-height:0;display:inline-flex;align-items:center;justify-content:center}}
body.rsiCollapsed #rsiFold svg{{transform:rotate(180deg)}}
#rsiLabels{{display:none;position:absolute;left:46px;top:5px;z-index:1;pointer-events:none;font-size:12px;line-height:17px;white-space:nowrap;font-variant-numeric:tabular-nums}}
body.m.pickExit #chart{{top:0;bottom:0}}
#exitPickBar{{display:none;position:fixed;left:50%;transform:translateX(-50%);bottom:calc(16px + env(safe-area-inset-bottom));z-index:100;align-items:center;gap:8px;background:#131722;border:1px solid #2a2e39;border-radius:999px;padding:8px 10px 8px 16px;box-shadow:0 8px 28px rgba(0,0,0,.55);white-space:nowrap}}
#exitPickBar button{{margin:0;width:44px;height:44px;border-radius:999px;display:inline-flex;align-items:center;justify-content:center;padding:0}}
#exitPickConfirm{{background:#00e676}}
#aimBar{{display:none;position:fixed;left:max(12px,env(safe-area-inset-left));bottom:calc(16px + env(safe-area-inset-bottom));z-index:100;align-items:center;background:rgba(19,23,34,.95);border:1px solid #2a2e39;border-radius:999px;padding:0 0 0 12px;white-space:nowrap;pointer-events:none;transition:opacity .15s}}
body.m #aimBar{{bottom:calc(80px + env(safe-area-inset-bottom))}}
#aimLabel{{font-size:12px;font-weight:600;color:#b2b5be;pointer-events:none}}
#aimBar button{{margin:0;width:44px;height:44px;pointer-events:auto;border-radius:999px;display:inline-flex;align-items:center;justify-content:center;padding:0}}
#toolUndo:disabled,#toolRedo:disabled{{opacity:.35}}
/* Countdown into the price axis (Tony Dec 20 2026, TV
   screenshot, superseding the chip above the time axis):
   current price over candle-close countdown in the bull/bear
   box inside the axis. DOM, not canvas, so the countdown
   ticks on its own 500ms clock without repainting;
   paintAxisLabels positions/colors it in the axis stack.
   Axis tightening (Tony Dec 20 2026 screenshot): no hyphen
   tick, axis minimumWidth 78 (was 80, then 84). Library
   label geometry (Tony Dec 21 2026 screenshots, ported
   from the Space axislabels.ts): box on the axis boundary
   like the library TP/entry labels, text at axis+10
   (padding-left 10px), width hugs the longer line; a
   weekly "6d 23:59:59" shrinks a font step to fit. */
#lastPriceLabel{{display:none;position:absolute;z-index:6;pointer-events:none;overflow:hidden;box-sizing:border-box;border-radius:0 2px 2px 0;padding-left:10px;font-family:-apple-system,BlinkMacSystemFont,'Trebuchet MS',Roboto,Ubuntu,sans-serif;font-size:12px;line-height:17px;font-variant-numeric:tabular-nums}}
#lastPriceLabel span{{display:block}}
/* Slide-to-pick (Tony Dec 24 2026, ADR slide-to-pick): up
   chevrons mark the slide controls, the column rises above the
   pressed one, the pill shows once. Phone layout only. */
body.m #tickerSearch,body.m .tfBtn{{touch-action:none;-webkit-touch-callout:none;user-select:none;-webkit-user-select:none}}
body.m #tickerSearch,body.m .tfBtn.active{{background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M5 15l7-7 7 7' fill='none' stroke='%23787b86' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E")!important;background-repeat:no-repeat!important;background-position:center 2px!important;background-size:9px 9px!important}}
#qsCol{{display:none;position:fixed;z-index:40;pointer-events:none;user-select:none;-webkit-user-select:none}}
#qsRows{{overflow:hidden;background:rgba(19,23,34,.95);border-radius:16px;box-shadow:0 0 0 1px #2a2e39,0 12px 32px rgba(0,0,0,.55)}}
.qsRow{{box-sizing:border-box;display:flex;align-items:center;justify-content:space-between;padding:0 12px;font-size:15px;line-height:1;white-space:nowrap;color:#d1d4dc}}
.qsRow.all{{color:#9aa0aa}}.qsRow.current{{color:#00e676;font-weight:700}}.qsRow.hot{{background:rgba(0,230,118,.2);color:#fff;font-weight:700}}
.qsRow.current::after{{content:'✓'}}
#qsName{{position:absolute;left:100%;margin-left:12px;font-size:32px;line-height:36px;font-weight:700;white-space:nowrap;color:#fff;text-shadow:0 2px 12px rgba(0,0,0,.9)}}
#qsHint{{display:none;position:fixed;left:8px;bottom:calc(65px + env(safe-area-inset-bottom));z-index:25;align-items:center;gap:6px;pointer-events:none;user-select:none;-webkit-user-select:none;background:rgba(19,23,34,.95);border:1px solid #2a2e39;border-radius:999px;padding:6px 12px;font-size:13px;font-weight:600;color:#d1d4dc}}
body.pickExit #qsHint{{display:none!important}}
</style></head>
<body><div id="bar"><input id="tickerSearch" value="{symbol}" readonly
style="background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:6px;padding:6px 10px;font-weight:700;width:110px;cursor:pointer">{tf_buttons} <span style="opacity:.6">Bitunix spot, log</span>
<div id="ohlc" style="font-size:13px;margin-top:2px"></div>
<button id="indsBtn" style="display:none">Indicators</button><div id="inds" style="font-size:13px;margin-top:2px">
<label><input type="checkbox" id="toggle" checked> Midpoints</label>
<label><input type="checkbox" id="openToggle"{toggle_attrs('opens',True)}> Opens</label>
<label><input type="checkbox" id="fvgToggle"{toggle_attrs('fvg',True)}> FVG</label>
<label><input type="checkbox" id="fvgInvToggle"{toggle_attrs('fvg',True)}> FVG 🚫</label>
<label><input type="checkbox" id="lineToggle"{toggle_attrs('trends',False)}> Trends</label>
<label><input type="checkbox" id="brokenToggle"{toggle_attrs('trends',False)}> Trends 💥</label>
<label><input type="checkbox" id="invToggle"{toggle_attrs('trends',False)}> Trends 🚫</label>
<label><input type="checkbox" id="rsiToggle"> RSI</label>
<label id="rsiAvgLabel" style="display:none"><input type="checkbox" id="rsiAvgToggle" checked> RSI Avg</label>
<label><input type="checkbox" id="positionsToggle" checked> Positions</label>
<label><input type="checkbox" id="pnlToggle"> P&amp;L / qty</label>
</div></div><div id="tools">
<button id="toolH" title="Horizontal Ray"><svg width="26" height="18" viewBox="0 0 26 18"><circle cx="5" cy="9" r="3" fill="currentColor"/><line x1="8" y1="9" x2="24" y2="9" stroke="currentColor" stroke-width="2"/></svg></button>
<button id="toolUndo" title="Undo drawing" aria-label="Undo drawing" disabled><svg width="20" height="18" viewBox="0 0 24 24"><path d="M9 14L4 9l5-5M4 9h9a7 7 0 0 1 0 14h-3" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
<button id="toolRedo" title="Redo drawing" aria-label="Redo drawing" disabled><svg width="20" height="18" viewBox="0 0 24 24"><path d="M15 14l5-5-5-5M20 9h-9a7 7 0 0 0 0 14h3" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
<button id="toolT" title="Trend Ray"><svg width="26" height="18" viewBox="0 0 26 18"><circle cx="4" cy="14" r="3" fill="currentColor"/><circle cx="15" cy="7" r="3" fill="currentColor"/><line x1="4" y1="14" x2="24" y2="2" stroke="currentColor" stroke-width="2"/></svg></button>
</div><div id="ctxMenu"><button id="ctxResetView">Reset View</button><button id="ctxRemoveAll"></button><button id="ctxMakeSetup" title="Make setup" aria-label="Make setup"><svg width="18" height="18" viewBox="0 0 24 24"><circle cx="12" cy="12" r="7" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/></svg></button><button id="ctxDelete" title="Delete"><svg width="18" height="18" viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6" fill="none" stroke="currentColor" stroke-width="2"/></svg></button></div><div id="tickerPane" style="display:none;position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.6)">
<div style="width:min(520px,90vw);margin:12vh auto;background:#131722;border-radius:12px;padding:18px">
<input id="tickerInput" placeholder="Search all Bitunix tickers" aria-label="Search tickers" style="width:100%;box-sizing:border-box;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px;padding:10px">
<div id="favHead" style="margin:14px 0 6px;opacity:.7">Favorites</div>
<div id="favList" style="max-height:55vh;overflow-y:auto"></div>
<div id="tickerCount" style="margin-top:10px;opacity:.6;font-size:12px"></div></div></div><div id="setupPane" style="display:none;position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.6)">
<div style="width:min(520px,94vw);max-height:88dvh;overflow-y:auto;margin:6vh auto;background:#131722;border-radius:12px;padding:18px 18px 0;box-sizing:border-box">
<div id="setupTitle" style="font-weight:700;font-size:16px"></div>
<div id="setupAnchors" style="opacity:.75;font-size:13px;margin:6px 0 12px;white-space:pre-line"></div>
<div style="margin:10px 0">Direction
<input type="hidden" id="suDirection">
<div role="group" aria-label="Direction" style="display:flex;gap:8px;margin-top:4px"><button type="button" data-seg="suDirection" data-val="long" data-on="#00e676" data-oncolor="#05070a" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Long</button><button type="button" data-seg="suDirection" data-val="short" data-on="#ff5252" data-oncolor="#ffffff" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Short</button></div></div>
<div style="margin:10px 0">Trigger
<input type="hidden" id="suTrigger">
<div role="group" aria-label="Trigger" style="display:flex;gap:8px;margin-top:4px"><button type="button" data-seg="suTrigger" data-val="close" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Close</button><button type="button" data-seg="suTrigger" data-val="line_limit" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Limit</button></div>
<div style="opacity:.65;font-size:12px;margin:6px 0">Close trigger waits for a candle close through the line (long close over, short close under). Limit rests inside the line and fills on touch.</div></div>
<div style="margin:10px 0">Trigger timeframe
<input type="hidden" id="suTf">
<div role="group" aria-label="Trigger timeframe" style="display:flex;gap:8px;margin-top:4px"><button type="button" data-seg="suTf" data-val="30m" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">30m</button><button type="button" data-seg="suTf" data-val="1h" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">1h</button><button type="button" data-seg="suTf" data-val="4h" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">4h</button><button type="button" data-seg="suTf" data-val="1d" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">1d</button><button type="button" data-seg="suTf" data-val="1w" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">1w</button></div></div>
<div style="margin:10px 0">Expiry (max wait from created)
<input type="hidden" id="suMaxWait">
<div role="group" aria-label="Expiry" style="display:flex;flex-wrap:wrap;gap:8px;margin-top:4px"><button type="button" data-seg="suMaxWait" data-val="" aria-pressed="false" style="flex:1 1 30%;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Default</button><button type="button" data-seg="suMaxWait" data-val="2 days" aria-pressed="false" style="flex:1 1 30%;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">2 Days</button><button type="button" data-seg="suMaxWait" data-val="1 week" aria-pressed="false" style="flex:1 1 30%;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">1 Week</button><button type="button" data-seg="suMaxWait" data-val="2 weeks" aria-pressed="false" style="flex:1 1 30%;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">2 Weeks</button><button type="button" data-seg="suMaxWait" data-val="1 month" aria-pressed="false" style="flex:1 1 30%;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">1 Month</button><button type="button" data-seg="suMaxWait" data-val="2 months" aria-pressed="false" style="flex:1 1 30%;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">2 Months</button></div>
<label style="display:block;margin:10px 0">Or pick an expiry date
<input id="suExpiry" type="datetime-local" aria-label="Expiry date" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px;color-scheme:dark"></label>
<div id="suExpiryHint" style="opacity:.65;font-size:12px;margin:6px 0"></div></div>
<label style="display:block;margin:10px 0">TP (optional, blank = no TP) <span id="suTpPct" style="color:#00e676;font-weight:700"></span>
<input id="suTp" inputmode="decimal" placeholder="No TP" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label>
<label style="display:block;margin:10px 0">SL (optional, blank = no SL) <span id="suSlPct" style="color:#ff5252;font-weight:700"></span>
<input id="suSl" inputmode="decimal" placeholder="No SL" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label>
<label style="display:block;margin:10px 0">Entry price (fill, blank = watching)
<input id="suEntry" inputmode="decimal" placeholder="Blank = not in position" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label>
<div style="opacity:.65;font-size:12px;margin:6px 0">Filled = live, in position. Blank = watching, not in position yet.</div>
<div style="margin:10px 0">Exit trigger
<input type="hidden" id="suExit">
<div role="radiogroup" aria-label="Exit trigger" style="margin-top:4px"><label style="display:flex;align-items:center;gap:10px;min-height:40px;padding:2px 0;font-size:16px;cursor:pointer"><input type="radio" name="suExitRadio" value="none" style="width:20px;height:20px;margin:0;accent-color:#2962ff;flex:none">No exit</label><label style="display:flex;align-items:center;gap:10px;min-height:40px;padding:2px 0;font-size:16px;cursor:pointer"><input type="radio" name="suExitRadio" value="existing" style="width:20px;height:20px;margin:0;accent-color:#2962ff;flex:none">Existing ray</label><label style="display:flex;align-items:center;gap:10px;min-height:40px;padding:2px 0;font-size:16px;cursor:pointer"><input type="radio" name="suExitRadio" value="draw_t" style="width:20px;height:20px;margin:0;accent-color:#2962ff;flex:none">Draw trend ray</label><label style="display:flex;align-items:center;gap:10px;min-height:40px;padding:2px 0;font-size:16px;cursor:pointer"><input type="radio" name="suExitRadio" value="draw_h" style="width:20px;height:20px;margin:0;accent-color:#2962ff;flex:none">Draw horizontal ray</label><label style="display:flex;align-items:center;gap:10px;min-height:40px;padding:2px 0;font-size:16px;cursor:pointer"><input type="radio" name="suExitRadio" value="price" style="width:20px;height:20px;margin:0;accent-color:#2962ff;flex:none">Type a price</label></div></div>
<input type="hidden" id="suExitLine">
<div id="suExitLineWrap" style="display:none;margin:10px 0;opacity:.85;font-size:14px"><span id="suExitLineText"></span></div>
<label id="suExitPriceWrap" style="display:none;margin:10px 0">Exit price
<input id="suExitPrice" inputmode="decimal" placeholder="Exit price" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label>
<div style="opacity:.65;font-size:12px;margin:6px 0">Exit defaults: long closes under the exit line, short closes over it. P&amp;L and quantity stay hidden unless you turn them on in Indicators.</div>
<div style="margin:10px 0">Instrument
<input type="hidden" id="suInstrument">
<div role="group" aria-label="Instrument" style="display:flex;gap:8px;margin-top:4px"><button type="button" data-seg="suInstrument" data-val="spot" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Spot</button><button type="button" data-seg="suInstrument" data-val="futures" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Futures</button></div></div>
<label id="suSizeWrap" style="display:none;margin:10px 0">Quantity
<input id="suSize" inputmode="decimal" placeholder="e.g. 0.5" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label>
<div id="suFutWrap" style="display:none">
<label style="display:block;margin:10px 0">Margin (USDT)
<input id="suMargin" inputmode="decimal" placeholder="e.g. 5" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label>
<label style="display:block;margin:10px 0">Leverage (x)
<input id="suLeverage" inputmode="decimal" placeholder="e.g. 5" style="display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;font-size:16px;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px"></label></div>
<div style="margin:10px 0">Category
<input type="hidden" id="suCategory">
<div role="group" aria-label="Category" style="display:flex;gap:8px;margin-top:4px"><button type="button" data-seg="suCategory" data-val="thesis" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Thesis</button><button type="button" data-seg="suCategory" data-val="reps" aria-pressed="false" style="flex:1;margin:0;padding:12px 8px;font-size:16px;background:#1e222d;color:#d1d4dc;border:1px solid #2a2e39;border-radius:8px;cursor:pointer">Reps</button></div></div>
<div id="suError" style="color:#ef5350;font-size:13px;min-height:18px"></div>
<textarea id="suSpec" readonly rows="9" style="display:none;width:100%;box-sizing:border-box;background:#1e222d;color:#fff;border:1px solid #2a2e39;border-radius:8px;padding:10px;font-size:13px"></textarea>
<div id="suFooter" style="position:sticky;bottom:0;background:#131722;margin:12px -18px 0;padding:8px 18px calc(16px + env(safe-area-inset-bottom))">
<div style="display:flex;gap:8px;flex-wrap:nowrap;white-space:nowrap">
<button id="suSave" style="flex:1;margin:0;padding:8px 12px;font-weight:700">Save</button>
<button id="suCancel" style="flex:1;margin:0;padding:8px 12px">Cancel</button>
<button id="suCopy" style="flex:1;margin:0;padding:8px 12px">Copy</button></div>
<div id="suDone" style="opacity:.75;font-size:13px;margin-top:8px"></div></div>
</div></div><div id="exitPickBar" role="dialog" aria-label="Pick exit ray"><span id="exitPickLabel" style="font-size:14px">Tap exit ray</span><button id="exitPickCancel" title="Cancel" aria-label="Cancel exit pick"><svg width="18" height="18" viewBox="0 0 24 24"><path d="M5 5l14 14M19 5L5 19" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg></button><button id="exitPickConfirm" title="Confirm exit ray" aria-label="Confirm exit ray" style="display:none"><svg width="20" height="20" viewBox="0 0 24 24"><path d="M4 12.5l5 5L20 6.5" fill="none" stroke="#05070a" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button></div><div id="chart"><button id="toCurrentBtn" title="Go to current bars" aria-label="Go to current bars"><svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 5l7 7-7 7M13 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button><div id="lastPriceLabel" role="timer" aria-label="Current price and time until the candle closes"><span id="lastPriceText"></span><span id="candleCountdown"></span></div></div>
<div id="rsiPane"><canvas id="rsiCanvas"></canvas><button id="rsiFold" type="button" aria-label="Collapse RSI" aria-expanded="true"><svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 9l7 7 7-7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button><span id="rsiLabels"><span id="rsiLabelRsi"></span> <span id="rsiLabelAvg"></span></span></div>
<div id="qsCol" aria-hidden="true"><div id="qsRows"></div><div id="qsName"></div></div>
<div id="qsHint" aria-hidden="true"><svg width="10" height="10" viewBox="0 0 24 24"><path d="M5 15l7-7 7 7" fill="none" stroke="#00e676" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></svg>Hold and slide up</div>
<div id="aimBar" role="dialog" aria-label="Draw ray"><span id="aimLabel"></span><button id="aimCancel" title="Cancel" aria-label="Cancel drawing"><svg width="18" height="18" viewBox="0 0 24 24"><path d="M5 5l14 14M19 5L5 19" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg></button></div>
<script>
const FAVORITES={json.dumps(FAVORITES)};
// Price precision (core catalog quotePrecision, spot wins; derived
// from magnitude offline). Every price label goes through fmtPrice
// so tiny prices (PEPE ~0.000004) never read 0.00.
const PRECISION={precision};
const fmtPrice=p=>Number(p).toFixed(PRECISION);
// All Bitunix tickers: catalog snapshot embedded by the CLI (empty
// when offline, Favorites still search). Ranking mirrors core
// search_catalog(); the Space asks core directly instead.
const CATALOG={json.dumps(catalog_entries or [])};
const pane=document.getElementById('tickerPane');
const tickerInput=document.getElementById('tickerInput');
function openTickerPane(query){{pane.style.display='block';
tickerInput.value=query;renderTickerList(query);tickerInput.focus();
tickerInput.setSelectionRange(query.length,query.length);}}
document.getElementById('tickerSearch').onclick=()=>openTickerPane('');
pane.onclick=e=>{{if(e.target===pane)pane.style.display='none';}};
const favList=document.getElementById('favList');
function tickerTier(q,e){{const sym=e.symbol,base=(e.base||'').toUpperCase(),name=(e.name||'').toUpperCase();
if(q===sym||q+'USDT'===sym)return 0;
if(q===base)return 1;
if(base.startsWith(q))return 2;
if(sym.startsWith(q))return 3;
if(name.startsWith(q)||name.split(' ').some(w=>w.startsWith(q)))return 4;
if(base.includes(q))return 5;
if(sym.includes(q))return 6;
if(name.includes(q))return 7;
return -1;}}
function tickerResults(query){{const q=query.toUpperCase().replace(/[\\s/_-]/g,'');
const by={{}};for(const e of CATALOG)by[e.symbol]=e;
const favEntry=f=>by[f]||{{symbol:f,base:f,quote:'',name:f==='MES1!'?'Micro E-mini S&P 500':null,spot:false,futures:false}};
if(!q)return FAVORITES.map(f=>({{...favEntry(f),favorite:true}}));
const pool=CATALOG.concat(FAVORITES.filter(f=>!by[f]).map(favEntry));
const qr={{USDT:0,USDC:1,USD:2}};
return pool.map(e=>({{e:e,t:tickerTier(q,e)}})).filter(x=>x.t>=0)
.sort((a,b)=>(FAVORITES.includes(b.e.symbol)-FAVORITES.includes(a.e.symbol))||a.t-b.t
||(b.e.spot-a.e.spot)||((qr[a.e.quote]??3)-(qr[b.e.quote]??3))
||a.e.symbol.length-b.e.symbol.length||a.e.symbol.localeCompare(b.e.symbol))
.slice(0,50).map(x=>({{...x.e,favorite:FAVORITES.includes(x.e.symbol)}}));}}
function renderTickerList(query){{const results=tickerResults(query);
document.getElementById('favHead').textContent=query.trim()?'Results':'Favorites';
document.getElementById('tickerCount').textContent=CATALOG.length
?CATALOG.length+' Bitunix tickers'+(query.trim()&&results.length===50?' · first 50 shown':''):'';
favList.innerHTML='';
if(!results.length){{const p=document.createElement('div');
p.textContent='No Bitunix ticker matches.';p.style.cssText='padding:10px;opacity:.7';
favList.appendChild(p);return;}}
for(const e of results){{const b=document.createElement('button');
b.setAttribute('aria-label','Show '+e.symbol);
b.style.cssText='display:flex;width:100%;align-items:center;gap:8px;text-align:left;margin:4px 0;padding:10px'
+(e.symbol==='{symbol}'?';color:#00e676;font-weight:700':'');
const sym=document.createElement('span');sym.textContent=e.symbol;b.appendChild(sym);
if(e.name){{const nm=document.createElement('span');nm.textContent=e.name;
nm.style.cssText='opacity:.6;font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
b.appendChild(nm);}}
if(e.favorite){{const st=document.createElement('span');st.textContent='★';
st.style.cssText='margin-left:auto;color:#f5c518;font-size:12px';b.appendChild(st);}}
if(e.futures&&!e.spot){{const bd=document.createElement('span');bd.textContent='futures only';
bd.style.cssText='margin-left:'+(e.favorite?'0':'auto')+';opacity:.65;font-size:11px;border:1px solid #2a2e39;border-radius:999px;padding:2px 7px;white-space:nowrap';
b.appendChild(bd);}}
b.onclick=()=>chooseTicker(e.symbol);
favList.appendChild(b);}}}}
// The one ticker switch: search results and the slide both land
// here. A static file embeds one symbol, so it only relabels.
let shownTicker='{symbol}';
function chooseTicker(sym){{shownTicker=sym;
document.getElementById('tickerSearch').value=sym;pane.style.display='none';
if(sym!=='{symbol}')document.getElementById('ohlc').textContent=sym+' loads in Chart Space';}}
tickerInput.addEventListener('input',()=>renderTickerList(tickerInput.value));
tickerInput.addEventListener('keydown',e=>{{if(e.key==='Enter'){{const first=favList.querySelector('button');if(first)first.click();}}
else if(e.key==='Escape')pane.style.display='none';}});
renderTickerList('');
const MQ=matchMedia('(pointer:coarse) and (max-width:900px)');
const MOBILE=MQ.matches;MQ.addEventListener('change',()=>location.reload());
if(MOBILE){{document.body.classList.add('m');
const bar=document.getElementById('bar');
bar.appendChild(document.getElementById('tools'));
document.body.prepend(document.getElementById('ohlc'));
const ts=document.getElementById('tickerSearch');ts.value=ts.value.replace(/USDT$/,'');
const ib=document.getElementById('indsBtn');ib.style.display='flex';ib.setAttribute('aria-label','Indicators');ib.title='Indicators';ib.innerHTML='<svg width="19" height="19" viewBox="0 0 24 24"><rect x="4" y="4" width="7" height="7" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><rect x="13" y="4" width="7" height="7" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><rect x="4" y="13" width="7" height="7" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><rect x="13" y="13" width="7" height="7" rx="2" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
bar.appendChild(ib);bar.appendChild(document.getElementById('inds'));
ib.onclick=()=>document.getElementById('inds').classList.toggle('open');}}
const DATASETS={json.dumps(payload)};
// Closes older than the first drawn bar, per timeframe (RSI
// convergence only, never drawn).
const RSI_WARMUP={json.dumps(rsi_warm or {})};
// Automatic TPT setup overlay (Tony Dec 20 2026): active
// setup files project entry/TP/SL/exit here; no P&L/qty.
// Space wrapper feeds the same shape from its mirror.
const TPT_OVERLAY={json.dumps(tpt_overlay or {'setups':[],'stale':False,'label':''})};
let curTf='{tf}';
// Candle-close countdown (Tony Dec 20 2026, TradingView
// style; Space-first into the price axis, core port here):
// time
// left in the forming bar from the same epoch-aligned period
// math as with_live(), HH:MM:SS with a day count on 1w,
// ceil so it never reads zero while the bar still forms.
const TF_SECS={{'30m':1800,'1h':3600,'4h':14400,'1d':86400,'1w':604800}};
function candleCountdownText(){{const secs=TF_SECS[curTf]||86400;
const now=Date.now()/1000;let left=Math.ceil((Math.floor(now/secs)+1)*secs-now);
if(left<0)left=0;const d=Math.floor(left/86400),h=Math.floor(left%86400/3600),
m=Math.floor(left%3600/60),ss=left%60,pad=n=>String(n).padStart(2,'0');
return (d>0?d+'d ':'')+pad(h)+':'+pad(m)+':'+pad(ss);}}
function paintCandleCountdown(){{const el=document.getElementById('candleCountdown');
if(!el)return;const box=document.getElementById('lastPriceLabel');
if(box)box.setAttribute('aria-label','Current price and time until the '+curTf+' candle closes');
el.textContent=candleCountdownText();}}
paintCandleCountdown();setInterval(paintCandleCountdown,500);
let data=DATASETS[curTf].data,fvgBoxes=DATASETS[curTf].fvg,openLevels=DATASETS[curTf].opens,
trendLines=DATASETS[curTf].lines,LINE_COLOR=DATASETS[curTf].color;
// Perf batches 1-4 (Dec 20 2026 audit): precompute per dataset,
// coalesce paints to one per frame, watch the price axis while
// a pointer is down. Midpoint defended test was O(n^2) on every
// paint; suffix min/max of closed closes makes it O(n) once:
// bull defended iff no later closed close under the midpoint
// (live candle excluded, it never undefends), bear mirrored.
// Body-height >=6px still decides per paint (scale-dependent).
let midDots=[],dataEpochs=[],midDotsKey=null;
const midDotsCache=new Map();
function datasetBarKey(){{const d=DATASETS[curTf];return curTf+':'+(d.barKey||data.length+':'+(data[data.length-2]?.time??''));}}
function precomputeDataset(){{dataEpochs=data.map(r=>typeof r.time==='number'?r.time:Date.parse(r.time)/1000);}}
// Lazy midpoints (Tony Dec 20 2026): dots compute only while
// selected, cached per timeframe+closed-bar key; a TF switch
// back or a toggle off/on inside the period is a cache hit,
// a new closed bar is a new key and recomputes.
function ensureMidDots(){{if(!on)return;
const key=datasetBarKey();
if(midDotsKey===key)return;
if(midDotsCache.has(key)){{midDots=midDotsCache.get(key);midDotsKey=key;return;}}
midDots=[];
const sufMin=new Array(data.length+1).fill(Infinity),sufMax=new Array(data.length+1).fill(-Infinity);
for(let j=data.length-2;j>=0;j--){{sufMin[j]=Math.min(data[j].close,sufMin[j+1]);sufMax[j]=Math.max(data[j].close,sufMax[j+1]);}}
for(let i=0;i<data.length;i++){{const r=data[i],mid=(r.open+r.close)/2,bull=r.close>=r.open;
const defended=bull?sufMin[i+1]>=mid:sufMax[i+1]<=mid;
if(defended)midDots.push({{i:i,mid:mid,bull:bull,hi:Math.max(r.open,r.close),lo:Math.min(r.open,r.close)}});}}
midDotsCache.set(key,midDots);
if(midDotsCache.size>20)midDotsCache.delete(midDotsCache.keys().next().value);
midDotsKey=key;}}
precomputeDataset();
function nearestIdx(epoch){{let lo=0,hi=dataEpochs.length-1;
while(lo<hi){{const m=(lo+hi)>>1;if(dataEpochs[m]<epoch)lo=m+1;else hi=m;}}
if(lo>0&&Math.abs(dataEpochs[lo-1]-epoch)<=Math.abs(dataEpochs[lo]-epoch))return lo-1;
return lo;}}
// Bar slots (Tony Dec 23 2026, ADR future-projection; Space
// cursor.ts is the port): a slot is an integer logical index.
// 0..data.length-1 are candles, then FUTURE_BARS dated future
// slots with no candle. Every cursor and anchor stands on a slot
// center; slots at or past data.length have no OHLC and never
// price snap. 500 = the max visible width, one full zoomed-out
// screen of future.
const FUTURE_BARS=500;
function tfSecs(){{return TF_SECS[curTf]||86400;}}
function lastSlot(){{return data.length-1+FUTURE_BARS;}}
function snapBarIdx(fractional){{if(!data.length)return 0;
return Math.max(0,Math.min(lastSlot(),Math.round(fractional)));}}
// Bar-start epoch of a slot: the candle's own epoch, else
// extrapolated by timeframe steps.
function epochAtBarIdx(idx){{const n=dataEpochs.length;if(!n)return 0;
if(idx>=n)return dataEpochs[n-1]+(idx-(n-1))*tfSecs();
return idx<0?dataEpochs[0]+idx*tfSecs():dataEpochs[idx];}}
// Slot for a persisted anchor/cursor time: past the live bar it
// extrapolates (never clamps back to the live bar), inside the
// data it nearest-matches a candle.
function idxForTime(epoch){{const n=dataEpochs.length;
if(!n||epoch<=dataEpochs[n-1])return nearestIdx(epoch);
return Math.min(lastSlot(),n-1+Math.round((epoch-dataEpochs[n-1])/tfSecs()));}}
// Future slot times in the live bar's own format (epoch seconds
// intraday, ISO date for 1d/1w), so tick marks date real bars.
function futureBarTimes(){{const out=[],n=data.length;if(!n)return out;
const iso=typeof data[n-1].time==='string';
for(let k=1;k<=FUTURE_BARS;k++){{const epoch=epochAtBarIdx(n-1+k);
out.push(iso?new Date(epoch*1000).toISOString().slice(0,10):epoch);}}
return out;}}
const chart=LightweightCharts.createChart(document.getElementById('chart'),
{{layout:{{background:{{color:'transparent'}},textColor:'{THEME['text']['hex']}'}},
grid:{{vertLines:{{color:'{THEME['grid']['hex']}'}},horzLines:{{visible:false}}}},
rightPriceScale:{{mode:LightweightCharts.PriceScaleMode.Logarithmic,minimumWidth:78,scaleMargins:{{top:0.05,bottom:0.05}}}},crosshair:{{horzLine:{{visible:false,labelVisible:false}},vertLine:{{visible:false,labelVisible:false}}}},handleScroll:{{mouseWheel:false,pressedMouseMove:true,horzTouchDrag:true,vertTouchDrag:true}},handleScale:{{mouseWheel:false,pinch:true,axisPressedMouseMove:true,axisDoubleClickReset:true}}}});
const candles=chart.addCandlestickSeries({{upColor:'{THEME['candle_bull']['hex']}',downColor:'{THEME['candle_bear']['hex']}',
wickUpColor:'{THEME['candle_bull']['hex']}',wickDownColor:'{THEME['candle_bear']['hex']}',borderVisible:false,lastValueVisible:false,
priceFormat:{{type:'price',precision:PRECISION,minMove:Math.pow(10,-PRECISION)}}}});
// Future slots ride as whitespace on their own invisible line
// series (overlay price scale: nothing paints, autoscale ignores
// it), which carries axis dates and grid past the live bar. The
// library still keeps the last two candles in view, so a view
// projects at most its own width minus two bars. Never on the candle series: a live series.update() throws
// once a later point exists on the same series.
const futureSeries=chart.addLineSeries({{priceScaleId:'future',lastValueVisible:false,
priceLineVisible:false,crosshairMarkerVisible:false}});
// Clear future first: a TF switch must never mix ISO-date and
// epoch times on one time scale. Callers re-apply the range.
function setBars(){{futureSeries.setData([]);candles.setData(data);
futureSeries.setData(futureBarTimes().map(time=>({{time:time}})));}}
setBars();
// Return to current / Reset View (Tony Dec 21 2026): current
// bars end at latest + 2-bar right offset. >> bottom-right
// shows only 15+ bars back in history (Tony Dec 23 2026: a
// quarter of the 60-bar phone screen, small nudges stay clean),
// never while projecting into the future; it preserves
// zoom/bar count.
// Right-click Reset View also restores default count:
// mobile 60, desktop 180 (initial load; never fitContent
// over prepended history). Space port: history.ts helpers.
const CURRENT_RIGHT_OFFSET_BARS=2,RETURN_BUTTON_AFTER_BARS=15;
function defaultVisibleBars(){{return Math.min(data.length,MOBILE?60:180);}}
function isScrolledBack(range){{return !!range&&data.length>0&&range.to<=data.length+CURRENT_RIGHT_OFFSET_BARS-RETURN_BUTTON_AFTER_BARS;}}
function currentBarsRange(){{const range=chart.timeScale().getVisibleLogicalRange();
const width=range?Math.max(4,Math.min(500,range.to-range.from)):defaultVisibleBars()+CURRENT_RIGHT_OFFSET_BARS;
const to=data.length+CURRENT_RIGHT_OFFSET_BARS;return{{from:to-width,to:to}};}}
function resetViewRange(){{const to=data.length+CURRENT_RIGHT_OFFSET_BARS;
return{{from:to-(defaultVisibleBars()+CURRENT_RIGHT_OFFSET_BARS),to:to}};}}
function updateToCurrentBtn(range){{const btn=document.getElementById('toCurrentBtn');if(!btn)return;
const r=range||chart.timeScale().getVisibleLogicalRange();
btn.style.display=isScrolledBack(r)&&!exitPick&&!drawAim?'flex':'none';}}
function goToCurrentBars(){{chart.timeScale().setVisibleLogicalRange(currentBarsRange());updateToCurrentBtn();drawMids();}}
function resetView(){{chart.timeScale().setVisibleLogicalRange(resetViewRange());
document.getElementById('ctxMenu').style.display='none';updateToCurrentBtn();drawMids();}}
document.getElementById('toCurrentBtn').addEventListener('pointerdown',e=>e.stopPropagation());
document.getElementById('toCurrentBtn').onclick=goToCurrentBars;
chart.timeScale().subscribeVisibleLogicalRangeChange(updateToCurrentBtn);
const fvgCanvas=document.createElement('canvas');
fvgCanvas.style.cssText='position:absolute;left:0;pointer-events:none;z-index:1;background:{THEME['background']['hex']}';
document.body.appendChild(fvgCanvas);
const overlay=document.createElement('canvas');
overlay.style.cssText='position:absolute;left:0;pointer-events:none;z-index:5';
document.body.appendChild(overlay);
let lastClick=0,lastPlaceKey='',drawings=[],selected=-1,dragAnchor=null,dragBefore=null,rayDrag=null;
let drawAim=null,drawG={{k:'idle'}},undoStack=[],redoStack=[],candidateIdx=-1;
const priceLines=new Map();let libLabels=[],axisLabels=[];let hoverIdx=null;let snapPrice=null,snapLabel='',cursorY=null,cursorX=null,ctrlDown=false;
// Static chart drawings persist per symbol in localStorage (Tony
// Dec 18); Chart Space persists server-side instead. Anchors carry
// time+price, idx remaps by time on load/TF (window shifts daily).
try{{const saved=JSON.parse(localStorage.getItem('drawings:'+'{symbol}')||'[]');if(Array.isArray(saved))drawings=saved;}}catch(_){{}}
// Setup overlay (Tony Dec 18): saved watching/live setups tied to a
// drawing id, so reanchoring the line updates the setup. Static
// chart persists in localStorage; Chart Space server-side. Saving
// a setup never places a trade.
let setups=[];
// Pick exit ray on chart (Tony Dec 18 2026): choosing Existing
// ray / Draw trend ray / Draw horizontal ray collapses the setup
// pane to the context bar (X cancel, check confirms the tapped or
// freshly drawn ray), hides bar/tools/indicators, highlights
// rays; pane returns with form state and scroll intact.
let exitPick=null,pickHoverId=null;
try{{const saved=JSON.parse(localStorage.getItem('setups:'+'{symbol}')||'[]');if(Array.isArray(saved))setups=saved;}}catch(_){{}}
for(const d of drawings)if(!d.id)d.id='d'+Date.now()+'-'+Math.random().toString(36).slice(2,8);
let OW=0,OH=0,PW=0,PH=0,inspecting=false,touchActive=false,pinching=false,lpTimer=null,downInfo=null,lastTouchAt=0,lastOhlcT=null;const pointers=new Map();
// Sticky cursor (Tony Dec 18): long-press places, release stays
// on that bar-slot center at the unsnapped price (Dec 23 2026
// horizontal snap, future slots included); continuing is relative glide only: capture
// cursor pos + touch start, move by delta, never snap to finger.
// Tap elsewhere glides it there, tap on it dismisses only.
let sticky=null,glide=null,mouseCursor=false,glideDrag=false,glideFrom=null;
function setSticky(e){{const a=anchorAt(e,true);sticky={{idx:a.idx,logical:a.idx,time:a.time,price:candles.coordinateToPrice(a.y)??a.price,snapLabel:snapLabel,snapPrice:snapPrice}};}}
function dismissSticky(){{sticky=null;glide=null;cursorX=cursorY=snapPrice=null;hoverIdx=null;lastOhlcT=null;showOhlc(data[data.length-1]);drawMids();}}
function glideTo(e){{const a=anchorAt(e,true);const r=data[a.idx];let sl='',sp=null;
if(r&&!ctrlDown){{const levels=[['O',r.open],['H',r.high],['L',r.low],['C',r.close],['M',(r.open+r.close)/2]];let bd=1e9;
for(const [lab,pr] of levels){{const y=candles.priceToCoordinate(pr);if(y!==null&&Math.abs(y-a.y)<bd){{bd=Math.abs(y-a.y);sl=lab;sp=pr;}}}}
if(bd>=24){{sl='';sp=null;}}}}
const sx=cursorX===null?a.x:cursorX,sy=cursorY===null?a.y:cursorY;
glide={{x0:sx,y0:sy,x1:xAtLogical(a.idx)??a.x,y1:a.y,t0:performance.now(),target:{{idx:a.idx,logical:a.idx,time:a.time,price:candles.coordinateToPrice(a.y)??a.price,snapLabel:sl,snapPrice:sp}}}};
requestAnimationFrame(glideStep);}}
function glideStep(now){{if(!glide)return;const k=Math.min(1,(now-glide.t0)/180),ez=1-Math.pow(1-k,3);
cursorX=glide.x0+(glide.x1-glide.x0)*ez;cursorY=glide.y0+(glide.y1-glide.y0)*ez;snapPrice=null;
const lg=fractionalLogicalAt(cursorX);
if(lg!==null){{hoverIdx=snapBarIdx(lg);cursorX=xAtLogical(hoverIdx)??cursorX;showOhlc(data[hoverIdx]);}}
if(k>=1){{sticky=glide.target;glide=null;hoverIdx=sticky.idx;showOhlc(data[sticky.idx]);}}
drawMids();if(glide)requestAnimationFrame(glideStep);}}
function chartBaseline(){{chart.applyOptions({{handleScroll:{{mouseWheel:false,pressedMouseMove:!drawAim,horzTouchDrag:!drawAim,vertTouchDrag:!drawAim}},handleScale:{{mouseWheel:false,pinch:true,axisPressedMouseMove:true,axisDoubleClickReset:true}}}});}}let on=true,fvgOn={str('fvg' in selected).lower()},fvgInvOn={str('fvg' in selected).lower()},lineOn=false,brokenOn=false,invOn=false,openOn={str('opens' in selected).lower()},positionsOn=true,pnlOn=false;
let savedDrawingsJson='',savedSetupsJson='';
function saveDrawings(){{try{{const dj=JSON.stringify(drawings),sj=JSON.stringify(setups);
if(dj!==savedDrawingsJson){{localStorage.setItem('drawings:'+'{symbol}',dj);savedDrawingsJson=dj;}}
if(sj!==savedSetupsJson){{localStorage.setItem('setups:'+'{symbol}',sj);savedSetupsJson=sj;}}}}catch(_){{}}}}
let remappedFor=null;
function remapDrawings(){{if(remappedFor===data)return;remappedFor=data;
for(const dr of drawings)for(const an of (dr.type==='h'?[dr.a]:[dr.a,dr.b]))
if(an&&an.time)an.idx=idxForTime(an.time);}}

// Setup overlay helpers: line geometry from the drawing itself, so
// dragging an anchor (reanchor) moves watching/live/exit overlays.
function linePoints(d,factor){{const rx=OW-(window.__axisW||65);factor=factor||1;
if(d.type==='h'){{const y=candles.priceToCoordinate(d.a.price*factor);
if(y===null)return null;const x=chart.timeScale().logicalToCoordinate(d.a.idx);
return[x===null?0:x,y,rx,y];}}
const x1=chart.timeScale().logicalToCoordinate(d.a.idx),y1=candles.priceToCoordinate(d.a.price*factor);
const x2=chart.timeScale().logicalToCoordinate(d.b.idx),y2=candles.priceToCoordinate(d.b.price*factor);
if(x1===null||y1===null||x2===null||y2===null)return null;
const slope=(Math.log(d.b.price)-Math.log(d.a.price))/(d.b.idx-d.a.idx||1);
const sp=Math.max(1,Math.abs(chart.timeScale().logicalToCoordinate(1)-chart.timeScale().logicalToCoordinate(0))||10);
const yEdge=candles.priceToCoordinate(d.b.price*factor*Math.exp(slope*(rx-x2)/sp));
return[x1,y1,rx,yEdge===null?y2:yEdge];}}
let badgeRects=[];const barFmt={{}};
// x is the point the pill's right edge sticks to (Tony
// Dec 22 2026: the setup's initial anchor, not the price
// axis); clamped inside the plot, pressed right toward
// the price axis when too few bars sit left of the
// anchor, never overflowing it (manage.ts setupBadgeX).
function setupBadge(ctx,text,x,y,color,outline){{ctx.font='bold 11px system-ui';
const w=ctx.measureText(text).width+14;const bx=Math.max(4,Math.min(x-w,OW-(window.__axisW||65)-w-2));
drawSetupBadge(ctx,text,bx,y,w,color,outline);}}
function drawSetupBadge(ctx,text,bx,y,w,color,outline){{
let by=Math.max(2,Math.min(y-9,(PH||OH)-20));
// Stack badges that would overlap (LIVE over EXIT) instead of covering.
for(let guard=0;guard<6;guard++){{const hit=badgeRects.find(r=>bx<r.x+r.w&&bx+w>r.x&&by<r.y+18&&by+18>r.y);
if(!hit)break;by=Math.max(2,hit.y-20);}}
badgeRects.push({{x:bx,y:by,w:w}});
ctx.fillStyle=color;ctx.beginPath();
if(ctx.roundRect)ctx.roundRect(bx,by,w,18,9);else ctx.rect(bx,by,w,18);
ctx.fill();if(outline){{ctx.strokeStyle=outline;ctx.lineWidth=2;ctx.stroke();}}ctx.fillStyle='#05070a';ctx.fillText(text,bx+7,by+13);}}
// Exit badge at the exit line's initial anchor (Tony Dec 21
// 2026), centered on it; when the anchor is out of view the
// badge clamps to the visible edge and its y follows the
// line at the clamped center, extrapolated from the two
// painted points. Horizontal exits keep their y.
function exitBadge(ctx,text,pts,color){{ctx.font='bold 11px system-ui';
const w=ctx.measureText(text).width+14;
const bx=Math.max(4,Math.min(pts[0]-w/2,OW-(window.__axisW||65)-w-2));
const cx=bx+w/2,dx=pts[2]-pts[0];
const y=dx?pts[1]+(cx-pts[0])*(pts[3]-pts[1])/dx:pts[1];
drawSetupBadge(ctx,text,bx,y,w,color);}}
// Axis labels stack + library price lines (Tony Dec 20 2026,
// synced from the Chart Space, axislabels.ts): no axis price
// may overlap another; labels stack flush in price order and
// only pass when the price actually crosses. Horizontal-ray
// (white/black), live-entry (blue/white), and TP/SL (green /
// bearish-red, black text) labels are series price lines with
// the line hidden, so the design is the current-price label's
// own and the library aligns them among themselves. Painted
// labels (cursor/snap, aim cursor, off-pane fallbacks, plus
// the two-line current-price box: price over countdown,
// 34px, bull/bear, library last-value label off because it
// is single-line only) stack around the library labels'
// aligned boxes; planLibraryLabels replicates the library
// align pass and demotes a label it leaves overlapping
// (pane-center straddle) to the painted stack. Entry
// protected over TP/SL over ray.
const AXIS_GAP=1;
function axisClusterTop(items,boundTop,boundBottom){{
let totalH=0,sum=0,off=0;
for(let i=0;i<items.length;i++){{const it=items[i];
if(i>0)off+=AXIS_GAP;
totalH+=it.height+(i>0?AXIS_GAP:0);
sum+=it.ideal-(off+it.height/2);off+=it.height;}}
const want=items.length?sum/items.length:boundTop;
return Math.max(boundTop,Math.min(want,boundBottom-totalH));}}
function axisStackGroup(items,boundTop,boundBottom,hardTop,hardBottom,centers){{
if(!items.length)return;
const totalH=items.reduce((s,it)=>s+it.height,0)+AXIS_GAP*(items.length-1);
let top=boundTop,bottom=boundBottom;
if(totalH>bottom-top){{const overflow=totalH-(bottom-top);
if(hardTop===hardBottom){{top-=overflow/2;bottom+=overflow/2;}}
else if(hardBottom){{top=bottom-totalH;}}
else{{bottom=top+totalH;}}}}
let clusters=items.map(it=>({{items:[it],totalH:it.height,top:axisClusterTop([it],top,bottom)}}));
for(;;){{let merged=false;
for(let i=0;i+1<clusters.length;i++){{const a=clusters[i],b=clusters[i+1];
if(b.top<a.top+a.totalH+AXIS_GAP-1e-9){{
const items2=[...a.items,...b.items];
const totalH2=a.totalH+AXIS_GAP+b.totalH;
clusters=[...clusters.slice(0,i),{{items:items2,totalH:totalH2,top:axisClusterTop(items2,top,bottom)}},...clusters.slice(i+2)];
merged=true;break;}}}}
if(!merged)break;}}
for(const c of clusters){{let y=c.top;
for(const it of c.items){{centers[it.idx]=y+it.height/2;y+=it.height+AXIS_GAP;}}}}}}
function stackAxisLabels(labels,paneH,fixedLabels){{
const centers=new Array(labels.length).fill(0);
const items=labels.map((l,idx)=>({{price:l.price,y:l.y,height:l.height,idx:idx,
ideal:Math.max(10,Math.min(l.y,Math.max(10,paneH-10)))}}));
items.sort((a,b)=>b.price-a.price||a.idx-b.idx);
if(!fixedLabels.length){{axisStackGroup(items,0,paneH,false,false,centers);return centers;}}
const obstacles=[];
for(const f of [...fixedLabels].sort((a,b)=>b.price-a.price)){{
const top=f.y-f.height/2,bottom=f.y+f.height/2;
const prev=obstacles[obstacles.length-1];
if(prev&&top<prev.bottom+AXIS_GAP){{prev.priceLo=f.price;
prev.top=Math.min(prev.top,top);prev.bottom=Math.max(prev.bottom,bottom);}}
else obstacles.push({{priceHi:f.price,priceLo:f.price,top:top,bottom:bottom}});}}
const bands=obstacles.map(()=>[]);bands.push([]);
for(const it of items){{let band=0;
while(band<obstacles.length&&obstacles[band].priceLo>=it.price)band++;
const inside=obstacles[band];
if(inside&&inside.priceLo<it.price&&it.price<inside.priceHi&&
it.price<(inside.priceHi+inside.priceLo)/2)band++;
bands[band].push(it);}}
bands.forEach((bandItems,band)=>{{
const above=band>0?obstacles[band-1]:null;
const below=band<obstacles.length?obstacles[band]:null;
axisStackGroup(bandItems,above?above.bottom+AXIS_GAP:0,
below?below.top-AXIS_GAP:paneH,!!above,!!below,centers);}});
return centers;}}
function alignLibraryLabels(labels,paneH){{
const centers=labels.map(l=>l.y);
labels.forEach((l,i)=>{{const half=Math.floor(l.height/2);
if(l.y>-half&&l.y<half)centers[i]=half;
if(l.y>paneH-half&&l.y<paneH+half)centers[i]=paneH-half;}});
const center=paneH/2;
const recalculate=(order,direction)=>{{
if(!order.length)return;
const first=order[0],initH=labels[first].height;
let spaceBefore=direction===1?center-((centers[first])-initH/2)
:(centers[first])-initH/2-center;
spaceBefore=Math.max(0,spaceBefore);
let groupStart=0;
for(let i=1;i<order.length;i++){{const view=order[i],prev=order[i-1];
const height=labels[prev].height;
const coordinate=centers[view],prevFixed=centers[prev];
const overlap=direction===1?coordinate>prevFixed-height
:coordinate<prevFixed+height;
if(overlap){{const fixed=prevFixed-height*direction;
centers[view]=fixed;
const edge=fixed-direction*height/2;
const out=direction===1?edge<0:edge>paneH;
if(out&&spaceBefore>0){{
const desired=direction===1?-1-edge:edge-paneH;
const shift=Math.min(desired,spaceBefore);
for(let k=groupStart;k<order.length;k++)centers[order[k]]+=direction*shift;
spaceBefore-=shift;}}}}
else{{groupStart=i;
spaceBefore=direction===1?prevFixed-height-coordinate
:coordinate-(prevFixed+height);}}}}}};
const top=labels.map((_,i)=>i).filter(i=>labels[i].y<=center)
.sort((a,b)=>labels[b].y-labels[a].y);
const bottom=labels.map((_,i)=>i).filter(i=>labels[i].y>center)
.sort((a,b)=>labels[a].y-labels[b].y);
recalculate(top,1);recalculate(bottom,-1);
return centers;}}
function planLibraryLabels(labels,paneH){{
let kept=[...labels];const demoted=[];
for(;;){{const centers=alignLibraryLabels(kept,paneH);
const placed=kept.map((l,i)=>({{...l,center:centers[i]}}))
.sort((a,b)=>a.center-b.center||b.price-a.price);
let victim=null;
for(let i=0;i+1<placed.length;i++){{const a=placed[i],b=placed[i+1];
if(b.center-b.height/2>=a.center+a.height/2-1e-9)continue;
const candidates=[a,b].filter(l=>l.demotable);
if(!candidates.length)continue;
victim=candidates.sort((x,y)=>y.priority-x.priority||y.center-x.center)[0];
break;}}
if(!victim)return{{kept:kept.map((l,i)=>({{...l,center:centers[i]}})),demoted:demoted}};
demoted.push(victim);
kept=kept.filter(l=>l.key!==victim.key);}}}}
// Sync the price-line set diff-only (create/remove on
// membership, applyOptions only on price/color change) and
// paint the collected painted labels stacked around the kept
// library boxes, copying the library label geometry (box on
// the axis boundary, width widest line+16, rounded right
// corners, text at axis+10, 5px tick in the text color;
// Space axislabels.ts AXIS_LABEL_* constants).
function paintAxisLabels(ctx,paneH,axisW,clipPane){{
const lastBar=data[data.length-1];
const lastY=lastBar?candles.priceToCoordinate(lastBar.close):null;
if(lastBar&&lastY!==null)axisLabels.push({{price:lastBar.close,y:lastY,height:34,
bg:lastBar.close>=lastBar.open?'{THEME['candle_bull']['hex']}':'{THEME['candle_bear']['hex']}',
fg:'#ffffff',text:fmtPrice(lastBar.close),subtext:candleCountdownText(),dom:true}});
else{{const box=document.getElementById('lastPriceLabel');if(box)box.style.display='none';}}
const plan=planLibraryLabels(libLabels.map(l=>({{key:l.key,price:l.price,y:l.y,height:17,demotable:true,
priority:l.key.indexOf('entry:')===0?1:(l.key.indexOf('ray:')===0?3:2)}})),paneH);
const demotedKeys=new Set(plan.demoted.map(l=>l.key));
for(const l of libLabels)if(demotedKeys.has(l.key))
axisLabels.push({{price:l.price,y:l.y,height:17,bg:l.bg,fg:l.fg,
text:fmtPrice(l.price)}});
const keptLib=libLabels.filter(l=>!demotedKeys.has(l.key));
const desired=new Map(keptLib.map(l=>[l.key,l]));
for(const [key,applied] of priceLines)if(!desired.has(key)){{
candles.removePriceLine(applied.line);priceLines.delete(key);}}
for(const l of keptLib){{const applied=priceLines.get(l.key);
if(!applied){{const line=candles.createPriceLine({{price:l.price,color:l.bg,
lineVisible:false,axisLabelVisible:true,axisLabelColor:l.bg,
axisLabelTextColor:l.fg,title:''}});
priceLines.set(l.key,{{line:line,price:l.price,bg:l.bg,fg:l.fg}});}}
else if(applied.price!==l.price||applied.bg!==l.bg||applied.fg!==l.fg){{
applied.line.applyOptions({{price:l.price,color:l.bg,
axisLabelColor:l.bg,axisLabelTextColor:l.fg}});
applied.price=l.price;applied.bg=l.bg;applied.fg=l.fg;}}}}
if(!axisLabels.length)return;
const centers=stackAxisLabels(axisLabels,paneH,
plan.kept.map(l=>({{price:l.price,y:l.center,height:l.height}})));
ctx.restore();
axisLabels.forEach((l,i)=>{{const cy=centers[i];
let fs=12;
const font=()=>fs+"px -apple-system, BlinkMacSystemFont, 'Trebuchet MS', Roboto, Ubuntu, sans-serif";
ctx.font=font();
const widest=()=>Math.max(ctx.measureText(l.text).width,
l.subtext?ctx.measureText(l.subtext).width:0);
while(fs>8&&widest()+16>axisW){{fs-=1;ctx.font=font();}}
const chartW=Math.floor(OW);const axisX=chartW-(chartW%2)-axisW;
if(l.dom){{const box=document.getElementById('lastPriceLabel');
if(box){{box.style.display='block';box.style.left=axisX+'px';
box.style.top=(cy-l.height/2)+'px';box.style.width=Math.max(0,Math.min(axisW,Math.ceil(widest())+16))+'px';
box.style.height=l.height+'px';box.style.backgroundColor=l.bg;
box.style.color=l.fg;box.style.fontSize=fs+'px';}}
const pt=document.getElementById('lastPriceText');if(pt)pt.textContent=l.text;
const cd=document.getElementById('candleCountdown');if(cd&&l.subtext)cd.textContent=l.subtext;
return;}}
const boxW=Math.ceil(ctx.measureText(l.text).width)+16;
const top=cy-l.height/2;
ctx.fillStyle=l.bg;ctx.beginPath();
if(ctx.roundRect)ctx.roundRect(axisX,top,boxW,l.height,[0,2,2,0]);
else ctx.rect(axisX,top,boxW,l.height);
ctx.fill();
ctx.fillStyle=l.fg;ctx.fillRect(axisX,cy-0.5,5,1);
ctx.textAlign='left';ctx.textBaseline='middle';
ctx.fillText(l.text,axisX+10,cy);
ctx.textBaseline='alphabetic';}});
clipPane();}}

// Imported TPT overlay geometry: anchors carry epoch+price, so
// the line is timeframe-independent (log-price vs time). The
// epoch->logical map extrapolates outside the loaded window
// instead of clamping, or an old anchor would bend the ray.
function epochToLogical(epoch){{const n=dataEpochs.length;if(!n)return 0;
const first=dataEpochs[0],last=dataEpochs[n-1];
const spacing=n>1&&dataEpochs[1]>first?dataEpochs[1]-first:3600;
if(epoch<=first)return (epoch-first)/spacing;
if(epoch>=last){{const sp=n>1&&last>dataEpochs[n-2]?last-dataEpochs[n-2]:spacing;
return n-1+(epoch-last)/sp;}}
let lo=0,hi=n-1;while(lo<hi){{const m=(lo+hi)>>1;
if(dataEpochs[m]<=epoch)lo=m+1;else hi=m;}}
const i=lo-1,start=dataEpochs[i],end=dataEpochs[i+1];
return end>start?i+(epoch-start)/(end-start):i;}}
function xAtLogical(logical){{const base=Math.floor(logical);
const bx=chart.timeScale().logicalToCoordinate(base);
const x0=chart.timeScale().logicalToCoordinate(0);
const x1=chart.timeScale().logicalToCoordinate(1);
const sp=x0!==null&&x1!==null?Math.abs(x1-x0):10;
if(bx!==null)return bx+(logical-base)*sp;
const lastX=chart.timeScale().logicalToCoordinate(data.length-1);
return lastX===null?null:lastX+(logical-(data.length-1))*sp;}}
// True fractional logical under an x (inverse of xAtLogical):
// the library's coordinateToLogical is ceil(), biased a bar
// late, so interpolate back from that bar's center.
function fractionalLogicalAt(x){{const ts=chart.timeScale(),ceil=ts.coordinateToLogical(x);
if(ceil===null)return null;
const cx=ts.logicalToCoordinate(ceil),x0=ts.logicalToCoordinate(0),x1=ts.logicalToCoordinate(1);
if(cx===null||x0===null||x1===null||x1<=x0)return ceil;
return ceil+(x-cx)/(x1-x0);}}
function tptLinePoints(line,factor){{if(!line||line.length!==2)return null;
factor=factor||1;const rx=OW-(window.__axisW||65);
const x1=xAtLogical(epochToLogical(line[0].time));
const x2=xAtLogical(epochToLogical(line[1].time));
const y1=candles.priceToCoordinate(line[0].price*factor);
const y2=candles.priceToCoordinate(line[1].price*factor);
if(x1===null||x2===null||y1===null||y2===null||x2===x1)return null;
return[x1,y1,rx,y2+(y2-y1)*(rx-x2)/(x2-x1)];}}
function tptHLine(ctx,price,startX,color,width,dash){{const y=candles.priceToCoordinate(price);
if(y===null)return null;const rx=OW-(window.__axisW||65);
ctx.strokeStyle=color;ctx.lineWidth=width;ctx.setLineDash(dash);
ctx.beginPath();ctx.moveTo(startX,y);ctx.lineTo(rx,y);ctx.stroke();
ctx.setLineDash([]);return y;}}
function drawTptSetups(ctx){{const rows=(TPT_OVERLAY&&TPT_OVERLAY.setups)||[];
for(const row of rows){{const ov=row.overlay;if(!ov)continue;
const live=ov.state==='live';if(live&&!positionsOn)continue;
const dirColor=ov.direction==='long'?'#00e676':'#ff5252';
const rx=OW-(window.__axisW||65);let badgeY=null;let badgeX=rx;let startX=0;
// Entry: live solid direction ray + blue axis price (no LIVE
// badge, no fill dot). Live entry/TP/SL anchor at the fill
// time when the payload carries one (entryTime), else the
// entry line's initial anchor, else the matching local ray's
// anchor, else the pane edge: setup files carry no fill
// timestamp today, so no fill point is ever invented.
// Watching: thin white ray like a normal horizontal ray
// (single 1.5px stroke, no outline/shading/glow; the 3px
// outer stroke read too thick, Tony Dec 22 2026), from
// its anchor right
// only; price-only entries use the matching local ray anchor.
const entryPts=tptLinePoints(ov.entryLine);
if(entryPts){{ctx.strokeStyle=live?'rgba(209,212,220,0.65)':'#ffffff';
ctx.lineWidth=live?2:1.5;ctx.setLineDash([]);ctx.beginPath();
ctx.moveTo(entryPts[0],entryPts[1]);ctx.lineTo(entryPts[2],entryPts[3]);
ctx.stroke();
badgeY=entryPts[3];badgeX=entryPts[0];startX=Math.max(0,Math.min(entryPts[0],rx));
if(!live&&ov.entryKind==='line_limit'&&ov.bufferPct>0){{
const twin=tptLinePoints(ov.entryLine,
ov.direction==='long'?1+ov.bufferPct/100:1-ov.bufferPct/100);
if(twin){{ctx.strokeStyle='rgba(255,255,255,0.55)';ctx.lineWidth=1;
ctx.setLineDash([2,4]);ctx.beginPath();ctx.moveTo(twin[0],twin[1]);
ctx.lineTo(twin[2],twin[3]);ctx.stroke();ctx.setLineDash([]);}}}}}}
if(ov.entryPrice&&(live||!entryPts)){{const fillX=live&&ov.entryTime?xAtLogical(epochToLogical(ov.entryTime)):null;
const anchorRay=entryPts?null:drawings.find(d=>d.type==='h'&&d.a.price===ov.entryPrice);
const ax=fillX!==null?fillX:(entryPts?entryPts[0]:(anchorRay?xAtLogical(anchorRay.a.idx):null));
startX=ax===null?0:Math.max(0,Math.min(ax,rx));if(ax!==null&&!entryPts)badgeX=ax;let y=null;
if(live)y=tptHLine(ctx,ov.entryPrice,startX,dirColor,2,[]);
else{{y=candles.priceToCoordinate(ov.entryPrice);
if(y!==null){{ctx.strokeStyle='#ffffff';ctx.lineWidth=1.5;ctx.setLineDash([]);
ctx.beginPath();ctx.moveTo(ax===null?0:ax,y);ctx.lineTo(rx,y);ctx.stroke();}}}}
if(y!==null){{badgeY=y;
if(live){{if(y>=0&&y<=PH)libLabels.push({{key:'entry:tpt:'+row.id,
price:ov.entryPrice,y:y,bg:'#2962ff',fg:'#ffffff'}});
else axisLabels.push({{price:ov.entryPrice,y:y,height:17,
bg:'#2962ff',fg:'#ffffff',
text:String(Number(ov.entryPrice.toPrecision(8)))}});}}}}}}
// TP green / SL red, axis price only; live dashes longer.
for(const [price,label,color,labelBg] of
[[ov.tp,'TP','#00e676','#00e676'],
[ov.sl,'SL','#ff5252','{THEME['candle_bear']['hex']}']]){{if(!price)continue;
const y=tptHLine(ctx,price,startX,color,1.5,live?[9,6]:[2,4]);
if(y===null)continue;
if(y>=0&&y<=PH)libLabels.push({{key:label.toLowerCase()+':tpt:'+row.id,
price:price,y:y,bg:labelBg,fg:'#05070a'}});
else if(live)axisLabels.push({{price:price,y:y,height:17,bg:labelBg,
fg:'#05070a',text:String(Number(price.toPrecision(8)))}});}}
// Exit: solid gunmetal line/price + condensed C-/C+ badge
// (Tony Dec 21 2026 pick over gold/silver swatches;
// theme setup_exit #7d8797 solid 2.5px, no dark casing/halo,
// badge background matches with dark text; only computed
// duplicates may suppress, hand drawings never do).
const exitPts=tptLinePoints(ov.exitLine);
if(exitPts){{ctx.strokeStyle='{THEME['setup_exit']['hex']}';
ctx.lineWidth=2.5;ctx.setLineDash([]);ctx.beginPath();
ctx.moveTo(exitPts[0],exitPts[1]);
ctx.lineTo(exitPts[2],exitPts[3]);ctx.stroke();ctx.setLineDash([]);
exitBadge(ctx,'Exit '+(ov.direction==='long'?'C-':'C+')+
(ov.exitTimeframe?' '+ov.exitTimeframe:''),exitPts,
'{THEME['setup_exit']['hex']}');}}
else if(ov.exitPrice){{const y=tptHLine(ctx,ov.exitPrice,0,
'{THEME['setup_exit']['hex']}',2.5,[]);
if(y!==null)exitBadge(ctx,'Exit '+(ov.direction==='long'?'C-':'C+')+
' '+Number(ov.exitPrice.toPrecision(8)),[0,y,rx,y],
'{THEME['setup_exit']['hex']}');}}
// Watching/retry badge distinguishes it from live at a glance;
// live needs none (solid direction ray). No P&L/qty, ever.
if(!live)setupBadge(ctx,(ov.status==='trigger_retry'?'Retry ':'Wait ')+
(ov.direction==='long'?'C+':'C-')+(ov.timeframe?' '+ov.timeframe:''),
badgeX,badgeY===null?24:(entryPts?entryPts[1]:badgeY),dirColor,dirColor);
else if(!ov.entryPrice)setupBadge(ctx,'LIVE '+ov.direction.toUpperCase()+
(ov.timeframe?' '+ov.timeframe:''),(entryPts?entryPts[0]:rx),badgeY===null?24:(entryPts?entryPts[1]:badgeY),dirColor);}}
// Stale mirror/source is labeled on the chart itself, not only
// in Manage: an old overlay must never read as current.
if(TPT_OVERLAY&&TPT_OVERLAY.stale&&TPT_OVERLAY.label){{
ctx.font='bold 11px system-ui';
const w=ctx.measureText(TPT_OVERLAY.label).width+14;
ctx.fillStyle='#ff5252';ctx.beginPath();
if(ctx.roundRect)ctx.roundRect(8,8,w,18,9);else ctx.rect(8,8,w,18);
ctx.fill();ctx.fillStyle='#05070a';
ctx.fillText(TPT_OVERLAY.label,15,21);}}}}
function drawSetups(ctx){{badgeRects=[];const byId=new Map(drawings.map(x=>[x.id,x]));const tpt=((TPT_OVERLAY&&TPT_OVERLAY.setups)||[]).map(r=>r.overlay).filter(Boolean);for(const su of setups){{const d=byId.get(su.drawingId);const localEntry=su.entryPrice??(d&&d.type==='h'?d.a.price:null);if(tpt.some(o=>o.direction===su.direction&&o.entryPrice===localEntry&&(o.tp||null)===(su.tp||null)&&(o.sl||null)===(su.sl||null)))continue;
if(!d)continue;const live=su.status==='live';
if(live&&!positionsOn)continue;
const dirColor=su.direction==='long'?'#00e676':'#ff5252';
const pts=linePoints(d);if(!pts)continue;
const expired=!live&&su.createdAt&&Date.now()>expiryMs(su.createdAt,su.maxWait,su.tf);
if(!live&&!expired){{ctx.strokeStyle='#ffffff';
ctx.lineWidth=1.5;ctx.setLineDash([]);ctx.beginPath();ctx.moveTo(pts[0],pts[1]);
ctx.lineTo(pts[2],pts[3]);ctx.stroke();}}
if(!live&&su.trigger==='line_limit'){{const twin=linePoints(d,su.direction==='long'?1.003:0.997);
if(twin){{ctx.strokeStyle='rgba(255,255,255,0.55)';ctx.lineWidth=1;ctx.setLineDash([2,4]);
ctx.beginPath();ctx.moveTo(twin[0],twin[1]);ctx.lineTo(twin[2],twin[3]);ctx.stroke();ctx.setLineDash([]);}}}}
let startX=pts[0];
if(live&&su.entryPrice){{const fillIdx=su.entryTime?nearestIdx(su.entryTime):null;
const fx=fillIdx===null?null:chart.timeScale().logicalToCoordinate(fillIdx),ey=candles.priceToCoordinate(su.entryPrice);
if(ey!==null){{if(fx!==null)startX=fx;const rx=OW-(window.__axisW||65);
ctx.strokeStyle=dirColor;ctx.lineWidth=2;ctx.setLineDash([]);
ctx.beginPath();ctx.moveTo(startX,ey);ctx.lineTo(rx,ey);ctx.stroke();
// No anchor/fill dot and no ENTRY word (Tony Dec 20 2026):
// the ray starts at the fill point, the price sits on the
// axis as a blue library price line (paintAxisLabels).
if(ey>=0&&ey<=PH)libLabels.push({{key:'entry:'+su.id,price:su.entryPrice,y:ey,bg:'#2962ff',fg:'#ffffff'}});
else axisLabels.push({{price:su.entryPrice,y:ey,height:17,bg:'#2962ff',fg:'#ffffff',text:String(Number(su.entryPrice.toPrecision(8)))}});}}}}
for(const [price,label,color,labelBg] of [[su.tp,'TP','#00e676','#00e676'],[su.sl,'SL','#ff5252','{THEME['candle_bear']['hex']}']]){{
if(!price)continue;const y=candles.priceToCoordinate(price);if(y===null)continue;
const rx=OW-(window.__axisW||65);ctx.strokeStyle=color;ctx.lineWidth=1.5;
// Live TP/SL dashes longer; watching dotted. Price on the
// axis only, no TP/SL word, no in-chart duplicate (Tony
// Dec 20 2026): TP green, SL bearish-red, black text both.
ctx.setLineDash(live?[9,6]:[2,4]);ctx.beginPath();ctx.moveTo(startX,y);ctx.lineTo(rx,y);ctx.stroke();
ctx.setLineDash([]);
if(y>=0&&y<=PH)libLabels.push({{key:label.toLowerCase()+':'+su.id,price:price,y:y,bg:labelBg,fg:'#05070a'}});
else if(live)axisLabels.push({{price:price,y:y,height:17,bg:labelBg,fg:'#05070a',text:String(Number(price.toPrecision(8)))}});}}
const exitD=su.exitDrawingId?byId.get(su.exitDrawingId):null;
if(exitD){{const ep=linePoints(exitD);
if(ep){{ctx.strokeStyle='{THEME['setup_exit']['hex']}';
ctx.lineWidth=2.5;ctx.setLineDash([]);ctx.beginPath();
ctx.moveTo(ep[0],ep[1]);ctx.lineTo(ep[2],ep[3]);ctx.stroke();
ctx.setLineDash([]);
exitBadge(ctx,'Exit '+(su.direction==='long'?'C-':'C+'),ep,
'{THEME['setup_exit']['hex']}');}}}}
else if(su.exitPrice){{const y=candles.priceToCoordinate(su.exitPrice);
if(y!==null){{const rx=OW-(window.__axisW||65);
ctx.strokeStyle='{THEME['setup_exit']['hex']}';
ctx.lineWidth=2.5;ctx.setLineDash([]);ctx.beginPath();
ctx.moveTo(startX,y);ctx.lineTo(rx,y);ctx.stroke();
ctx.setLineDash([]);
exitBadge(ctx,'Exit '+(su.direction==='long'?'C-':'C+')+' '+Number(su.exitPrice.toPrecision(8)),[startX,y,rx,y],'{THEME['setup_exit']['hex']}');}}}}
// No LIVE badge (Tony Dec 20 2026): the green/red entry ray
// itself means live. Watching/expired keep their badge; the
// explicit P&L / qty toggle shows its numbers alone.
const parts=[];
if(!live){{parts.push((expired?'Expired ':'Wait ')+(su.direction==='long'?'C+':'C-')+' '+su.tf);
if(su.createdAt)parts.push('exp '+fmtExpiryShort(expiryMs(su.createdAt,su.maxWait,su.tf)));}}
if(pnlOn){{parts.push(su.instrument==='futures'?su.margin+' USDT x'+su.leverage:'qty '+su.size);
if(live&&su.entryPrice&&data.length){{const last=data[data.length-1].close;
const pnl=(last/su.entryPrice-1)*100*(su.direction==='long'?1:-1);
parts.push((pnl>=0?'+':'')+pnl.toFixed(2)+'%');}}}}
if(parts.length)setupBadge(ctx,parts.join(' · '),pts[0],pts[1],expired?'#b0bec5':dirColor,expired?'#b0bec5':dirColor);}}drawTptSetups(ctx);}}
let paintRaf=0;
function drawMids(){{if(paintRaf)return;
paintRaf=requestAnimationFrame(()=>{{paintRaf=0;applyRsiCursor();paintMids();paintRsi();}});}}
// Price-axis watch (batch 1): dragging the axis (or vertical
// pan) rescales price with no library event, so overlays used
// to lag/jump until the next redraw. While a pointer is down
// (plus a few settle frames for double-click reset/autoscale),
// probe the price at the pane top each frame and repaint only
// when it moved. Idle cost zero: loop stops when stable.
let axisRaf=0,axisSentinel=null,axisStable=0;const axisPointers=new Set();
function axisWatchStep(){{axisRaf=0;
const top=candles.coordinateToPrice(0);
if(top!==null&&axisSentinel!==null&&Math.abs(top/axisSentinel-1)>1e-9){{axisStable=0;drawMids();}}
else axisStable++;
axisSentinel=top;
if(axisPointers.size>0||axisStable<3)axisRaf=requestAnimationFrame(axisWatchStep);}}
function startAxisWatch(id){{if(id!==undefined)axisPointers.add(id);
axisStable=0;if(!axisRaf)axisRaf=requestAnimationFrame(axisWatchStep);}}
// Bar-start label for any slot, real or future: PT with time
// intraday, UTC date only on 1d/1w.
function epochLabel(epoch){{const intraday=curTf!=='1d'&&curTf!=='1w',tz=intraday?'America/Los_Angeles':'UTC',parts={{}};
(barFmt[tz]??=new Intl.DateTimeFormat('en-US',{{timeZone:tz,weekday:'short',day:'2-digit',month:'short',year:'2-digit',hour:'2-digit',minute:'2-digit',hour12:true}})).formatToParts(new Date(epoch*1000)).forEach(x=>parts[x.type]=x.value);
return parts.weekday+' '+parts.day+' '+parts.month+" '"+parts.year+
(intraday?' '+parts.hour+(parts.minute==='00'?'':':'+parts.minute)+' '+parts.dayPeriod:'');}}
function paintDatePill(ctx,x,idx,clipPane){{const label=epochLabel(epochAtBarIdx(idx));
ctx.font='12px system-ui';const w=ctx.measureText(label).width+16;
const lx=Math.max(0,Math.min(x-w/2,PW-w));
ctx.restore();ctx.fillStyle='#2a2e39';ctx.fillRect(lx,OH-24,w,20);
ctx.fillStyle='#fff';ctx.fillText(label,lx+8,OH-10);clipPane();}}
function paintMids(){{syncAimBar();remapDrawings();saveDrawings();const ctx=overlay.getContext('2d');
const chartEl=document.getElementById('chart');
overlay.style.top=chartEl.offsetTop+'px';fvgCanvas.style.top=chartEl.offsetTop+'px';overlay.style.left=chartEl.offsetLeft+'px';fvgCanvas.style.left=chartEl.offsetLeft+'px';let axisW=65;try{{axisW=chart.priceScale('right').width()||65;}}catch(e){{}} let timeH=0;try{{timeH=chart.timeScale().height()||0;}}catch(e){{}} overlay.style.clipPath='none';fvgCanvas.style.clipPath='inset(0 '+axisW+'px '+timeH+'px 0)';window.__axisW=axisW;
const dpr=window.devicePixelRatio||1;OW=chartEl.clientWidth;OH=chartEl.clientHeight;PW=Math.max(0,OW-axisW);PH=Math.max(0,OH-timeH);
if(drawAim&&!drawAim.cursor)seedAimCursor();
for(const cv of [overlay,fvgCanvas]){{const cw=Math.round(OW*dpr),ch=Math.round(OH*dpr);
if(cv.width!==cw||cv.height!==ch){{cv.width=cw;cv.height=ch;}}cv.style.width=OW+'px';cv.style.height=OH+'px';}}
ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,OW,OH);
// Pane clip (Tony Dec 19): chart content never paints over the
// price axis or time-axis footer; only the axis labels below
// restore/unclip to draw in their axis, then re-clip.
const clipPane=()=>{{ctx.save();ctx.beginPath();ctx.rect(0,0,PW,PH);ctx.clip();}};
clipPane();
libLabels=[];axisLabels=[];
if(sticky&&!inspecting&&!drawAim&&!dragAnchor&&!rayDrag&&!glide&&!mouseCursor){{cursorX=chart.timeScale().logicalToCoordinate(sticky.logical??sticky.idx);cursorY=candles.priceToCoordinate(sticky.price);hoverIdx=sticky.idx;snapLabel=sticky.snapLabel;snapPrice=sticky.snapPrice;}}

const spacing=data.length>1?Math.abs(chart.timeScale().logicalToCoordinate(data.length-1)-chart.timeScale().logicalToCoordinate(data.length-2))||10:10;
const fctx=fvgCanvas.getContext('2d');
fctx.setTransform(dpr,0,0,dpr,0,0);fctx.clearRect(0,0,OW,OH);



if(!exitPick)for(const b of fvgBoxes){{if(b.mitigated?!fvgInvOn:!fvgOn)continue;const x1=chart.timeScale().timeToCoordinate(b.start);
const x2=chart.timeScale().timeToCoordinate(b.end);if(x1===null||x2===null)continue;
const y1=candles.priceToCoordinate(b.hi),y2=candles.priceToCoordinate(b.lo);
if(y1===null||y2===null)continue;
fctx.fillStyle=b.bull?(b.mitigated?'{rgba('fvg_bull_mitigated')}':'{rgba('fvg_bull_live')}')
:(b.mitigated?'{rgba('fvg_bear_mitigated')}':'{rgba('fvg_bear_live')}');
// Unmitigated projects to the price axis (Dec 23 2026);
// mitigated keeps its fixed end.
const boxRight=b.mitigated?x2+spacing:PW;
fctx.fillRect(x1,y1,Math.max(boxRight-x1,2),y2-y1);}}



if(!exitPick)for(const L of trendLines){{if(L.broken?!brokenOn:L.invalidated?!invOn:!lineOn)continue;{{const x1=chart.timeScale().timeToCoordinate(L.x1);
const x2=chart.timeScale().timeToCoordinate(L.x2);if(x1===null||x2===null)continue;
const y1=candles.priceToCoordinate(L.y1),y2=candles.priceToCoordinate(L.y2);
if(y1===null||y2===null)continue;
ctx.strokeStyle=L.broken?(L.kind==='high'?'{rgba('line_broken_bull')}':'{rgba('line_broken_bear')}')
:L.invalidated?LINE_COLOR.replace('0.9','0.35'):LINE_COLOR;
ctx.setLineDash(L.invalidated?[6,5]:[]);
ctx.lineWidth=1.5;ctx.beginPath();ctx.moveTo(x1,y1);
const rightEdge=(L.broken||L.invalidated)?x2:OW-(window.__axisW||65);const barsBeyond=(rightEdge-x2)/spacing;
const yEdge=candles.priceToCoordinate(L.y2*Math.exp(L.slope*barsBeyond));
ctx.lineTo(rightEdge,yEdge===null?y2:yEdge);ctx.stroke();
}}}}

if(openOn&&!exitPick)for(const o of openLevels){{const x1=chart.timeScale().timeToCoordinate(o.start);
const y=candles.priceToCoordinate(o.price);if(x1===null||y===null)continue;
ctx.strokeStyle=o.bull?'{rgba('open_bull')}':'{rgba('open_bear')}';
ctx.setLineDash([]);ctx.lineWidth=1;ctx.beginPath();
ctx.lineWidth=4;ctx.moveTo(x1-spacing*0.395,y);ctx.lineTo(x1+spacing*0.395,y);ctx.stroke();}}
const suByDrawing=new Map(setups.map(x=>[x.drawingId,x]));
// Selection is an index, candidate resolves to ONE instance
// (newest id match): id equality lights every duplicate-id
// drawing's anchors on one click (Tony Dec 21 2026).
let candIdx=(exitPick&&candidateIdx>=0&&drawings[candidateIdx]&&drawings[candidateIdx].id===exitPick.candidateId)?candidateIdx:-1;if(candIdx<0&&exitPick&&exitPick.candidateId)for(let i=drawings.length-1;i>=0;i--)if(drawings[i].id===exitPick.candidateId){{candIdx=i;break;}}
for(let di=0;di<drawings.length;di++){{const d=drawings[di];
const suForLine=suByDrawing.get(d.id);
// Pick mode: eligible rays glow amber (exit color), the setup's
// own ray mutes (not pickable), candidate/hover burn brighter,
// other rays dim while drawing a fresh exit ray.
const isCand=di===candIdx;
const isSetupLine=exitPick&&exitPick.setupId===d.id;
const eligible=exitPick&&exitPick.kind==='existing'&&!isSetupLine;
ctx.shadowColor=isCand||eligible?'rgba(255,183,77,0.8)':'transparent';
ctx.shadowBlur=isCand?10:(eligible?(pickHoverId===d.id?10:6):0);
ctx.strokeStyle=exitPick?(isCand?'#ffb74d':isSetupLine?'rgba(209,212,220,0.35)':eligible?(pickHoverId===d.id?'#ffb74d':'rgba(255,183,77,0.85)'):'rgba(255,255,255,0.35)'):(suForLine&&suForLine.status==='live'&&positionsOn?'rgba(209,212,220,0.65)':'#ffffff');
ctx.lineWidth=isCand?3:(eligible?(pickHoverId===d.id?3:2.5):(di===selected&&!exitPick?2:1.5));ctx.setLineDash([]);
ctx.beginPath();
if(d.type==='h'){{const y=candles.priceToCoordinate(d.a.price);
if(y!==null){{const x=chart.timeScale().logicalToCoordinate(d.a.idx);
ctx.moveTo(x===null?0:x,y);ctx.lineTo(OW-(window.__axisW||65),y);}}}}
else{{const x1=chart.timeScale().logicalToCoordinate(d.a.idx),y1=candles.priceToCoordinate(d.a.price);
const x2=chart.timeScale().logicalToCoordinate(d.b.idx),y2=candles.priceToCoordinate(d.b.price);
if(x1!==null&&y1!==null&&x2!==null&&y2!==null){{ctx.moveTo(x1,y1);
const rx=OW-(window.__axisW||65);
const slope=(Math.log(d.b.price)-Math.log(d.a.price))/(d.b.idx-d.a.idx||1);
const bars=(rx-x2)/Math.max(1,spacing);
ctx.lineTo(rx,candles.priceToCoordinate(d.b.price*Math.exp(slope*bars)));}}}}
ctx.stroke();ctx.shadowBlur=0;ctx.shadowColor='transparent';
// Horizontal Ray price label (Tony Dec 20 2026): white
// background black text library price line, stays white
// while selected/pick-highlighted (states, not diagram
// color). Trend rays none. Off-pane none. A live entry at
// the ray's own price keeps only its blue label.
if(d.type==='h'){{const y=candles.priceToCoordinate(d.a.price);
const entryDup=!exitPick&&suForLine&&suForLine.status==='live'&&positionsOn&&suForLine.entryPrice===d.a.price;
if(y!==null&&y>=0&&y<=PH&&!entryDup)
libLabels.push({{key:'ray:'+d.id,price:d.a.price,y:y,bg:'#ffffff',fg:'#000000'}});}}
// Anchor is just a solid dot, no inner color (Tony Dec 20
// 2026): blue selected, amber exit candidate, radius 3.
if(isCand||(di===selected&&!exitPick&&!drawAim)){{for(const a of (d.type==='h'?[d.a]:[d.a,d.b])){{
const ax=chart.timeScale().logicalToCoordinate(a.idx),ay=candles.priceToCoordinate(a.price);
if(ax!==null&&ay!==null){{ctx.beginPath();ctx.arc(ax,ay,3,0,7);
ctx.fillStyle=isCand?'#ffb74d':'#2962ff';ctx.fill();}}}}}}}}
if(!exitPick)drawSetups(ctx);
// Aim cursor paint: blue crosshair + preview ray + solid
// dot, amber while drawing an exit ray; axis price label in
// the cursor color, stacked with the rest. Confirmed
// drawings stay white.
if(drawAim&&drawAim.cursor){{const cur=drawAim.cursor;
const color=exitPick?'#ffb74d':'#2962ff';
const faint=exitPick?'rgba(255,183,77,0.55)':'rgba(41,98,255,0.55)';
const cx=chart.timeScale().logicalToCoordinate(cur.logical);
const price=cur.snapPrice!==null?cur.snapPrice:cur.price;
const cy=candles.priceToCoordinate(price);
const rx=OW-(window.__axisW||65);
if(cx!==null){{ctx.strokeStyle=faint;ctx.setLineDash([4,4]);ctx.lineWidth=1;
ctx.beginPath();ctx.moveTo(cx,0);ctx.lineTo(cx,PH);ctx.stroke();ctx.setLineDash([]);
paintDatePill(ctx,cx,cur.idx,clipPane);}}
if(cy!==null){{ctx.strokeStyle=faint;ctx.setLineDash([4,4]);ctx.lineWidth=1;
ctx.beginPath();ctx.moveTo(0,cy);ctx.lineTo(rx,cy);ctx.stroke();ctx.setLineDash([]);
axisLabels.push({{price:price,y:cy,height:17,bg:color,
fg:exitPick?'#05070a':'#ffffff',text:fmtPrice(price)}});
if(cur.snapPrice!==null&&cy>=0&&cy<=PH){{
const snapText=cur.snapLabel+' '+fmtPrice(cur.snapPrice);
ctx.font='12px system-ui';
const snapTop=cy-26<2?cy+8:cy-26;
const sw=ctx.measureText(snapText).width+12;
ctx.fillStyle='rgba(19,23,34,0.92)';ctx.fillRect(4,snapTop,sw,18);
ctx.fillStyle='#fff';ctx.fillText(snapText,10,snapTop+13);}}}}
if(drawAim.first){{const ax=chart.timeScale().logicalToCoordinate(drawAim.first.idx);
const ay=candles.priceToCoordinate(drawAim.first.price);
if(ax!==null&&ay!==null){{ctx.beginPath();ctx.arc(ax,ay,3,0,7);
ctx.fillStyle=color;ctx.fill();
if(cx!==null&&cy!==null){{const ey=cx===ax?cy:ay+(cy-ay)*(rx-ax)/(cx-ax);
ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(rx,ey);
ctx.strokeStyle=exitPick?'rgba(255,183,77,0.7)':'rgba(41,98,255,0.6)';
ctx.lineWidth=2;ctx.stroke();}}}}}}
if(drawAim.kind==='h'&&cx!==null&&cy!==null){{
ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(rx,cy);
ctx.strokeStyle=exitPick?'rgba(255,183,77,0.7)':'rgba(41,98,255,0.6)';
ctx.lineWidth=2;ctx.stroke();}}
if(cx!==null&&cy!==null){{ctx.beginPath();ctx.arc(cx,cy,3,0,7);
ctx.fillStyle=color;ctx.fill();}}}}
const showCursor=!drawAim&&(!exitPick||exitPick.kind!=='existing');
if(showCursor&&cursorX!==null){{ctx.strokeStyle='rgba(255,255,255,0.35)';
ctx.setLineDash([4,4]);ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(cursorX,0);
ctx.lineTo(cursorX,OH);ctx.stroke();ctx.setLineDash([]);
if(hoverIdx!==null&&data.length)paintDatePill(ctx,cursorX,hoverIdx,clipPane);}}
if(showCursor&&snapPrice===null&&cursorY!==null){{ctx.strokeStyle='rgba(255,255,255,0.35)';
ctx.setLineDash([4,4]);ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(0,cursorY);
ctx.lineTo(OW-(window.__axisW||65),cursorY);ctx.stroke();ctx.setLineDash([]);
const cp=candles.coordinateToPrice(cursorY);
if(cp!==null)axisLabels.push({{price:cp,y:cursorY,height:17,bg:'{THEME['border']['hex']}',fg:'#ffffff',text:fmtPrice(cp)}});}}
if(showCursor&&snapPrice!==null){{const sy=candles.priceToCoordinate(snapPrice);
if(sy!==null){{ctx.strokeStyle='rgba(255,255,255,0.6)';ctx.setLineDash([4,4]);
ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(0,sy);
ctx.lineTo(OW-(window.__axisW||65),sy);ctx.stroke();ctx.setLineDash([]);
const snapText=snapLabel+' '+fmtPrice(snapPrice);
ctx.font='12px system-ui';
if(sy>=0&&sy<=PH){{const snapTop=sy-26<2?sy+8:sy-26;
const sw=ctx.measureText(snapText).width+12;
ctx.fillStyle='rgba(19,23,34,0.92)';ctx.fillRect(4,snapTop,sw,18);
ctx.fillStyle='#fff';ctx.fillText(snapText,10,snapTop+13);}}
axisLabels.push({{price:snapPrice,y:sy,height:17,bg:'{THEME['border']['hex']}',fg:'#ffffff',text:fmtPrice(snapPrice)}});}}}}
paintAxisLabels(ctx,PH,axisW,clipPane);
if(!on||exitPick){{ctx.restore();return;}}
ensureMidDots();
for(const dot of midDots){{const x=chart.timeScale().logicalToCoordinate(dot.i);
if(x===null)continue;
const yTop=candles.priceToCoordinate(dot.hi);
const yBot=candles.priceToCoordinate(dot.lo);
if(yTop===null||yBot===null||yBot-yTop<6)continue;
const yMid=candles.priceToCoordinate(dot.mid);if(yMid===null)continue;
ctx.beginPath();ctx.arc(x,yMid,2.5,0,7);
ctx.fillStyle=dot.bull?'{THEME['midpoint_bull']['hex']}':'{THEME['midpoint_bear']['hex']}';ctx.fill();}}ctx.restore();}}
let clamping=false;
chart.timeScale().subscribeVisibleLogicalRangeChange(r=>{{drawMids();
if(!r||clamping)return;const w=r.to-r.from;if(w>=4&&w<=500)return;
const nw=Math.max(4,Math.min(500,w)),c=(r.from+r.to)/2;clamping=true;
chart.timeScale().setVisibleLogicalRange({{from:c-nw/2,to:c+nw/2}});clamping=false;}});
// x/y stay the raw pointer point for hit-testing; idx/time are
// the snapped slot. A pointer in the price axis reads the
// pane-edge slot, never one hidden behind the axis.
function anchorAt(e,touch){{const rect=document.getElementById('chart').getBoundingClientRect();
const x=e.clientX-rect.left,y=e.clientY-rect.top;
const idx=snapBarIdx(fractionalLogicalAt(Math.min(x,Math.max(0,OW-(window.__axisW||65))))??0);
let price=candles.coordinateToPrice(y);
if(!e.ctrlKey&&data[idx]){{const r=data[idx];
const levels=[r.open,r.high,r.low,r.close,(r.open+r.close)/2];
let best=null,bd=1e9;
for(const pr of levels){{const py=candles.priceToCoordinate(pr);
if(py!==null&&Math.abs(py-y)<bd){{bd=Math.abs(py-y);best=pr;}}}}
if(best!==null&&bd<(touch?24:14))price=best;}}
return {{idx:idx,price:price,x:x,y:y,time:data.length?epochAtBarIdx(idx):null}};}}
// Cursor x for a pointer: its slot center; inside the price
// axis it stays raw (clipped by the pane).
function slotX(x,idx){{return x>Math.max(0,OW-(window.__axisW||65))?x:(xAtLogical(idx)??x);}}
document.getElementById('toolH').onclick=()=>drawAim&&drawAim.kind==='h'?endDrawAim():startDrawAim('h');
document.getElementById('toolT').onclick=()=>drawAim&&drawAim.kind==='t'?endDrawAim():startDrawAim('t');
document.getElementById('toolUndo').onclick=()=>undoDrawings();
document.getElementById('toolRedo').onclick=()=>redoDrawings();
document.getElementById('aimCancel').onclick=()=>endDrawAim();
const chartEl2=document.getElementById('chart');
function hitDrawing(a,touch){{for(let di=drawings.length-1;di>=0;di--){{const d=drawings[di];
let dist=1e9;
if(d.type==='h'){{const y=candles.priceToCoordinate(d.a.price);if(y!==null)dist=Math.abs(y-a.y);}}
else{{const x1=chart.timeScale().logicalToCoordinate(d.a.idx),y1=candles.priceToCoordinate(d.a.price);
const x2=chart.timeScale().logicalToCoordinate(d.b.idx),y2=candles.priceToCoordinate(d.b.price);
if(x1!==null&&y1!==null&&x2!==null&&y2!==null&&x2!==x1)dist=Math.abs(y1+(y2-y1)*(a.x-x1)/(x2-x1)-a.y);}}
if(dist<(touch?20:8))return di;}}return -1;}}
function updateCursor(e,touch){{const a=anchorAt(e,touch);cursorX=slotX(a.x,a.idx);cursorY=a.y;hoverIdx=a.idx;
const r=data[a.idx];showOhlc(r);snapPrice=null;snapLabel='';
if(r&&!ctrlDown){{const levels=[['O',r.open],['H',r.high],['L',r.low],['C',r.close],['M',(r.open+r.close)/2]];
let best=null,bd=1e9;
for(const [lab,pr] of levels){{const y=candles.priceToCoordinate(pr);
if(y!==null&&Math.abs(y-a.y)<bd){{bd=Math.abs(y-a.y);best=[lab,pr];}}}}
if(best&&bd<(touch?24:14)){{snapLabel=best[0];snapPrice=best[1];}}}}}}
function resizeChart(){{const el=document.getElementById('chart');
if(MOBILE||exitPick)chart.resize(el.clientWidth,el.clientHeight);
else chart.resize(innerWidth-48,innerHeight-96-rsiPane.offsetHeight);}}
// Ray drawing (synced from the Chart Space drawaim.ts).
// Mobile (Tony Dec 20 2026): arm Horizontal/Trend Ray, the
// aim cursor seeds in the pane center snapped OHLC+M, tap+drag
// past 10px moves it relative in data space (raw price +
// snapped bar slot re-projected + pointer delta, never jumps
// to the finger) and release leaves it, a still tap confirms
// the anchor at the cursor (tap point never applied, hold time
// irrelevant, pointercancel never confirms); trend reseeds
// center for anchor 2; pinch zooms with the cursor kept and
// its tail never confirms. Desktop (Tony Dec 21 2026): no
// center seed, the cursor IS the anchor: hover moves it
// absolute, click places it, click+hold+move drags the placed
// anchor absolute, release confirms; anchor 2 repeats. X pill
// / tool toggle / Escape cancels both. Exit-ray Draw aims the
// same way, amber, and the
// context-bar check still confirms the drawn candidate.
// Isolation is the design: own cursor + gesture owner
// (drawAim/drawG), handlers route first and return, and
// nothing here reads or writes sticky/glide/inspect state, so
// a sticky cursor up before arming returns after drawing.
// Blue (#2962ff) is the placement cursor; drawings stay
// white, the anchor is a solid blue dot radius 3.
function aimSnapAt(x,y,touch){{
const axisW=window.__axisW||65;
let timeH=0;try{{timeH=chart.timeScale().height()||0;}}catch(_){{}}
const paneW=Math.max(0,OW-axisW),paneH=Math.max(0,OH-timeH);
x=Math.max(0,Math.min(x,paneW));y=Math.max(0,Math.min(y,paneH));
const fractional=fractionalLogicalAt(x);
if(fractional===null||!data.length)return null;
const idx=snapBarIdx(fractional);
const raw=candles.coordinateToPrice(y);
const r=data[idx];
if(raw===null||!(raw>0))return null;
let snapLabel='',snapPrice=null;
if(r&&!ctrlDown){{let bd=1e9;
for(const [lab,pr] of [['O',r.open],['H',r.high],['L',r.low],['C',r.close],['M',(r.open+r.close)/2]]){{
const ly=candles.priceToCoordinate(pr);
if(ly!==null&&Math.abs(ly-y)<bd){{bd=Math.abs(ly-y);snapLabel=lab;snapPrice=pr;}}}}
if(bd>=(touch?24:14)){{snapLabel='';snapPrice=null;}}}}
showOhlc(r);
return{{idx:idx,logical:idx,time:epochAtBarIdx(idx),
price:raw,snapLabel:snapLabel,snapPrice:snapPrice}};}}
function seedAimCursor(){{
if(!drawAim)return;
if(!MOBILE){{drawAim.cursor=null;return;}}
if(!data.length)return;
const axisW=window.__axisW||65;
let timeH=0;try{{timeH=chart.timeScale().height()||0;}}catch(_){{}}
drawAim.cursor=aimSnapAt(Math.max(0,OW-axisW)/2,Math.max(0,OH-timeH)/2,MOBILE);}}
function aimCursorAtEvent(e){{
const rect=chartEl2.getBoundingClientRect();
const x=e.clientX-rect.left,y=e.clientY-rect.top;
const axisW=window.__axisW||65;
let timeH=0;try{{timeH=chart.timeScale().height()||0;}}catch(_){{}}
if(x<0||y<0||x>OW-axisW||y>OH-timeH)return null;
return aimSnapAt(x,y,e.pointerType==='touch');}}
// Drawing aim chip (Tony Dec 22 2026, loved it): tiny
// status+X bottom-left, no instruction text or wide pill
// over the chart; only the X takes touches, and the chip
// fades while dragging/pinching. Exit-pick drawing keeps
// its context bar instead.
function syncAimBar(){{
const bar=document.getElementById('aimBar');
if(!bar)return;
if(!drawAim||exitPick){{bar.style.display='none';return;}}
bar.style.display='flex';
const aiming=drawG.k==='drag'||drawG.k==='pinch'||drawG.k==='desktop';
bar.style.opacity=aiming?'0':'1';
document.getElementById('aimCancel').style.pointerEvents=aiming?'none':'auto';
document.getElementById('aimLabel').textContent=
drawAim.kind==='h'?'Horizontal':(drawAim.stage===2?'Trend 2/2':'Trend 1/2');}}
function startDrawAim(kind){{
drawAim={{kind:kind,stage:1,cursor:null,first:null}};
drawG={{k:'idle'}};
pointers.clear();aimPinch=null;
seedAimCursor();
document.getElementById('toolH').classList.toggle('active',kind==='h');
document.getElementById('toolT').classList.toggle('active',kind==='t');
chartBaseline();syncAimBar();drawMids();}}
function endDrawAim(){{
if(!drawAim&&drawG.k==='idle')return;
drawAim=null;drawG={{k:'idle'}};aimPinch=null;
document.getElementById('toolH').classList.remove('active');
document.getElementById('toolT').classList.remove('active');
chartBaseline();syncAimBar();drawMids();}}
function confirmAimAnchor(){{
if(!drawAim||!drawAim.cursor)return;
const cur=drawAim.cursor;
const anchor={{idx:cur.idx,price:cur.snapPrice!==null?cur.snapPrice:cur.price,time:cur.time}};
if(drawAim.kind==='t'&&drawAim.stage===1){{
drawAim.first=anchor;drawAim.stage=2;drawAim.cursor=null;
seedAimCursor();syncAimBar();syncExitPickBar();drawMids();return;}}
const nd=drawAim.kind==='h'?
{{id:'d'+Date.now()+'-'+Math.random().toString(36).slice(2,8),type:'h',a:anchor}}:
{{id:'d'+Date.now()+'-'+Math.random().toString(36).slice(2,8),type:'t',a:drawAim.first,b:anchor}};
// Exit candidate: undo snapshot is the pre-pick state pushed
// on confirm (cancel discards, never undoable). Plain draw:
// snapshot before the create.
if(!exitPick)pushUndo();
drawings.push(nd);
selected=drawings.length-1;
if(exitPick){{exitPick.candidateId=nd.id;candidateIdx=drawings.length-1;}}
endDrawAim();
if(exitPick)syncExitPickBar();
drawMids();}}
let aimPinch=null;
function beginAimPinch(){{
if(pointers.size!==2)return;
const ids=[...pointers.keys()];
const p0=pointers.get(ids[0]),p1=pointers.get(ids[1]);
const r=chart.timeScale().getVisibleLogicalRange();
const rect=chartEl2.getBoundingClientRect();
if(!p0||!p1||!r)return;
const midX=(p0.x+p1.x)/2;
const anchor=fractionalLogicalAt(midX-rect.left);
const anch=anchor===null?(r.from+r.to)/2:anchor;
aimPinch={{ids:ids,dist:Math.max(24,Math.hypot(p1.x-p0.x,p1.y-p0.y)),
midX:midX,from:r.from,width:r.to-r.from,anchor:anch,
frac:(anch-r.from)/(r.to-r.from)}};}}
function aimPinchMove(e){{
if(!aimPinch)return;
const p0=pointers.get(aimPinch.ids[0]),p1=pointers.get(aimPinch.ids[1]);
const rect=chartEl2.getBoundingClientRect();
if(!p0||!p1)return;
const dist=Math.hypot(p1.x-p0.x,p1.y-p0.y);
if(dist<24)return;
const midX=(p0.x+p1.x)/2;
const paneW=Math.max(1,rect.width-(window.__axisW||65));
const nw=Math.max(4,Math.min(500,aimPinch.width*aimPinch.dist/dist));
const frac=aimPinch.frac+(midX-aimPinch.midX)/paneW;
const from=aimPinch.anchor-frac*nw;
e.preventDefault();
chart.timeScale().setVisibleLogicalRange({{from:from,to:from+nw}});
drawMids();}}
function drawDown(e){{
const touch=e.pointerType==='touch';
ctrlDown=e.ctrlKey;
if(touch){{pointers.set(e.pointerId,{{x:e.clientX,y:e.clientY}});
touchActive=true;lastTouchAt=Date.now();}}
if(touch&&pointers.size>=2){{
drawG={{k:'pinch'}};pinching=true;
e.preventDefault();e.stopPropagation();
chart.applyOptions({{handleScroll:false,handleScale:false}});
beginAimPinch();return;}}
if(drawG.k!=='idle')return;
if(!touch&&e.button!==0)return;
if(!MOBILE){{drawG={{k:'desktop',id:e.pointerId}};
if(drawAim)drawAim.cursor=aimCursorAtEvent(e);
e.preventDefault();e.stopPropagation();
chart.applyOptions({{handleScroll:false,handleScale:false}});
try{{chartEl2.setPointerCapture(e.pointerId);}}catch(_){{}}
drawMids();return;}}
drawG={{k:'pending',id:e.pointerId,x0:e.clientX,y0:e.clientY}};
e.preventDefault();e.stopPropagation();
chart.applyOptions({{handleScroll:false,handleScale:false}});
try{{chartEl2.setPointerCapture(e.pointerId);}}catch(_){{}}}}
function drawMove(e){{
const touch=e.pointerType==='touch';
ctrlDown=e.ctrlKey;
if(touch&&pointers.has(e.pointerId))
pointers.set(e.pointerId,{{x:e.clientX,y:e.clientY}});
if(drawG.k==='pinch'){{if(touch)aimPinchMove(e);return;}}
if(!MOBILE){{if(drawG.k==='idle'||(drawG.k==='desktop'&&e.pointerId===drawG.id)){{
if(drawAim)drawAim.cursor=aimCursorAtEvent(e);
if(drawG.k==='desktop')e.preventDefault();
drawMids();}}return;}}
if(drawG.k==='pending'&&e.pointerId===drawG.id){{
if(Math.hypot(e.clientX-drawG.x0,e.clientY-drawG.y0)<=10)return;
drawG={{k:'drag',id:drawG.id,ox:e.clientX,oy:e.clientY,
startPrice:drawAim&&drawAim.cursor?drawAim.cursor.price:0,
startLogical:drawAim&&drawAim.cursor?drawAim.cursor.logical:0}};}}
if(drawG.k!=='drag'||e.pointerId!==drawG.id)return;
e.preventDefault();
const sx=chart.timeScale().logicalToCoordinate(drawG.startLogical);
const sy=candles.priceToCoordinate(drawG.startPrice);
if(sx===null||sy===null)return;
const hit=aimSnapAt(sx+(e.clientX-drawG.ox),sy+(e.clientY-drawG.oy),touch);
if(hit&&drawAim)drawAim.cursor=hit;
drawMids();}}
function drawUp(e){{
const touch=e.pointerType==='touch';
if(touch){{pointers.delete(e.pointerId);lastTouchAt=Date.now();
if(pointers.size===0)touchActive=false;}}
axisPointers.delete(e.pointerId);startAxisWatch();
if(drawG.k==='pinch'){{
if(pointers.size===0){{drawG={{k:'idle'}};pinching=false;aimPinch=null;chartBaseline();}}
drawMids();return;}}
if(drawG.k==='desktop'&&e.pointerId===drawG.id){{
drawG={{k:'idle'}};
if(e.type!=='pointercancel')confirmAimAnchor();
if(drawAim)chartBaseline();drawMids();return;}}
if(drawG.k==='pending'&&e.pointerId===drawG.id){{
drawG={{k:'idle'}};
if(e.type!=='pointercancel')confirmAimAnchor();
chartBaseline();drawMids();return;}}
if(drawG.k==='drag'&&e.pointerId===drawG.id){{
drawG={{k:'idle'}};chartBaseline();drawMids();}}}}
// Drawing edit polish (Tony Dec 20 2026): drag the selected
// white ray by its body (horizontal: price only; trend: both
// anchors translate, shape kept), blue anchor dots mark the
// selection, Delete/Backspace deletes, Ctrl/Cmd+Z undo and
// Ctrl+Shift+Z / Ctrl+Y redo every drawing op (create,
// delete, clear, anchor/ray move). Snapshot stack: drawings
// + setups + selection, localStorage persists on paint.
// One press = exactly one snapshot (Tony Dec 21 2026: undo
// seemed to remove ALL drawings): held-key auto-repeat is
// ignored in the keydown below, or each repeat pops the next
// snapshot and walks the stack back to empty.
function undoSnapshot(){{
return{{drawings:JSON.parse(JSON.stringify(drawings)),
setups:JSON.parse(JSON.stringify(setups)),selected:selected}};}}
function pushUndoSnapshot(snap){{
undoStack.push(snap);
if(undoStack.length>50)undoStack.shift();
redoStack=[];syncUndoButtons();}}
function pushUndo(){{pushUndoSnapshot(undoSnapshot());}}
function syncUndoButtons(){{
const u=document.getElementById('toolUndo'),r=document.getElementById('toolRedo');
if(u)u.disabled=!undoStack.length;
if(r)r.disabled=!redoStack.length;}}
function applyUndoSnapshot(snap){{
drawings=snap.drawings;setups=snap.setups;
selected=Math.min(snap.selected,drawings.length-1);
document.getElementById('ctxMenu').style.display='none';
syncUndoButtons();drawMids();}}
function undoDrawings(){{
if(!undoStack.length||drawAim||exitPick)return;
redoStack.push(undoSnapshot());
if(redoStack.length>50)redoStack.shift();
applyUndoSnapshot(undoStack.pop());}}
function redoDrawings(){{
if(!redoStack.length||drawAim||exitPick)return;
undoStack.push(undoSnapshot());
if(undoStack.length>50)undoStack.shift();
applyUndoSnapshot(redoStack.pop());}}
function deleteSelectedDrawing(){{
if(selected<0||drawAim||exitPick)return;
pushUndo();
const gone=drawings[selected];
drawings.splice(selected,1);
setups=setups.filter(x=>x.drawingId!==gone.id);
for(const su of setups)if(su.exitDrawingId===gone.id)su.exitDrawingId=null;
selected=-1;
document.getElementById('ctxMenu').style.display='none';
drawMids();}}
function removeAllDrawings(){{
if(!drawings.length&&!setups.length)return;
pushUndo();
drawings=[];setups=[];selected=-1;
document.getElementById('ctxMenu').style.display='none';
drawMids();}}
// Snap a dragged ray price to the OHLC+M level of the candle
// under the pointer when within threshold of the anchor's y;
// Shift/Ctrl frees it (buffer off the level).
function raySnapPrice(price,idx,touch,free){{
if(free||!data[idx])return price;
const r=data[idx],py=candles.priceToCoordinate(price);
if(py===null)return price;
let best=null,bd=1e9;
for(const pr of [r.open,r.high,r.low,r.close,(r.open+r.close)/2]){{
const ly=candles.priceToCoordinate(pr);
if(ly!==null&&Math.abs(ly-py)<bd){{bd=Math.abs(ly-py);best=pr;}}}}
return best!==null&&bd<(touch?24:14)?best:price;}}
function applyRayDrag(e){{
// Instance-exact (audit Dec 21 2026): drag the selected
// instance by index, never an id twin; bail if it moved.
const d=drawings[rayDrag.idx]&&drawings[rayDrag.idx].id===rayDrag.id?
drawings[rayDrag.idx]:null;
if(!d)return;
const rect=chartEl2.getBoundingClientRect();
const x=e.clientX-rect.left,y=e.clientY-rect.top;
const pNow=candles.coordinateToPrice(y);
const pStart=candles.coordinateToPrice(rayDrag.y0-rect.top);
if(pNow===null||pStart===null||!(pStart>0))return;
const ratio=pNow/pStart;
const spacing=data.length>1?
Math.abs(chart.timeScale().logicalToCoordinate(data.length-1)-
chart.timeScale().logicalToCoordinate(data.length-2))||10:10;
const fractional=fractionalLogicalAt(x);
const idx=fractional===null?d.a.idx:snapBarIdx(fractional);
const free=e.ctrlKey||e.shiftKey;
if(d.type==='h'){{
const price=raySnapPrice(rayDrag.before.a.price*ratio,idx,rayDrag.touch,free);
d.a={{idx:rayDrag.before.a.idx,price:price,time:rayDrag.before.a.time}};
updateCursor(e,rayDrag.touch);return;}}
const shift=Math.round((e.clientX-rayDrag.x0)/spacing);
const ai=snapBarIdx(rayDrag.before.a.idx+shift);
const bi=snapBarIdx(rayDrag.before.b.idx+shift);
let aPrice=rayDrag.before.a.price*ratio;
const snapped=raySnapPrice(aPrice,idx,rayDrag.touch,free);
const factor=snapped/aPrice;aPrice=snapped;
d.a={{idx:ai,price:aPrice,time:epochAtBarIdx(ai)}};
d.b={{idx:bi,price:rayDrag.before.b.price*ratio*factor,time:epochAtBarIdx(bi)}};
updateCursor(e,rayDrag.touch);}}
// Arm a ray-body drag on the selected drawing (anchor grab
// already failed): press on the white ray, drag moves the
// whole ray, still tap keeps the tap-select menu. Touch
// scroll starting on an unselected ray still scrolls.
function armRayDrag(e,touch){{
if(selected<0||drawAim)return false;
if(exitPick&&!(exitPick.candidateId&&drawings[selected]&&
drawings[selected].id===exitPick.candidateId))return false;
const hit=hitDrawing(anchorAt(e,touch),touch);
if(hit!==selected)return false;
const d=drawings[selected];
rayDrag={{id:d.id,idx:selected,pointerId:e.pointerId,x0:e.clientX,y0:e.clientY,
at:Date.now(),touch:touch,moved:false,snap:undoSnapshot(),
before:JSON.parse(JSON.stringify({{a:d.a,b:d.b||null}}))}};
e.preventDefault();e.stopPropagation();
chart.applyOptions({{handleScroll:false,handleScale:false}});
try{{chartEl2.setPointerCapture(e.pointerId);}}catch(_){{}}
return true;}}
function restoreDragBefore(){{
if(rayDrag){{const d=drawings[rayDrag.idx]&&drawings[rayDrag.idx].id===rayDrag.id?drawings[rayDrag.idx]:null;
if(d){{d.a=rayDrag.before.a;if(rayDrag.before.b)d.b=rayDrag.before.b;}}
rayDrag=null;}}
if(dragAnchor&&dragBefore){{const d=drawings[dragBefore.idx]&&drawings[dragBefore.idx].id===dragBefore.drawingId?drawings[dragBefore.idx]:null;
if(d){{d.a=dragBefore.before.a;if(dragBefore.before.b)d.b=dragBefore.before.b;}}
dragAnchor=null;dragBefore=null;}}}}

function syncExitPickBar(){{if(!exitPick)return;
const cand=!!exitPick.candidateId;
const eligible=drawings.some(d=>d.id!==exitPick.setupId);
document.getElementById('exitPickLabel').textContent=cand?'Confirm exit ray':
exitPick.kind==='existing'?(eligible?'Tap exit ray':'No other rays to pick'):
exitPick.kind==='draw_h'?(MOBILE?'Drag, tap confirms exit ray':'Click places exit ray, hold+move adjusts'):
(drawAim&&drawAim.stage===2?(MOBILE?'Drag, tap confirms anchor 2':'Click places anchor 2, hold+move adjusts'):
(MOBILE?'Drag, tap confirms anchor 1':'Click places anchor 1, hold+move adjusts'));
document.getElementById('exitPickConfirm').style.display=cand?'inline-flex':'none';}}
function startExitPick(kind){{if(exitPick||!setupDrawing)return;
const priorExit=document.getElementById('suExit').value;
const priorLine=document.getElementById('suExitLine').value;
document.getElementById('suExit').value=kind;
exitPick={{kind:kind,setupId:setupDrawing.id,priorExit:priorExit,priorLine:priorLine,undoSnap:undoSnapshot(),
candidateId:(kind==='existing'&&priorLine&&priorLine!==setupDrawing.id&&
drawings.some(d=>d.id===priorLine))?priorLine:null}};candidateIdx=exitPick.candidateId?drawings.findIndex(d=>d.id===exitPick.candidateId):-1;
pickHoverId=null;sticky=null;glide=null;cursorX=cursorY=snapPrice=null;
document.getElementById('ctxMenu').style.display='none';
// Pane collapses (hidden, not rebuilt): form values + scroll stay.
document.getElementById('setupPane').style.display='none';
document.body.classList.add('pickExit');
document.getElementById('exitPickBar').style.display='flex';
// Draw options arm aiming (mobile center / desktop cursor); existing just taps.
if(kind==='draw_t'||kind==='draw_h')startDrawAim(kind==='draw_t'?'t':'h');
else endDrawAim();
resizeChart();seedAimCursor();syncExitPickBar();drawMids();}}
function endExitPick(){{exitPick=null;candidateIdx=-1;pickHoverId=null;
document.body.classList.remove('pickExit');
document.getElementById('exitPickBar').style.display='none';
document.getElementById('setupPane').style.display='block';
endDrawAim();resizeChart();paintSegs();syncSetupSubfields();drawMids();}}
function cancelExitPick(){{if(!exitPick)return;
const pick=exitPick;
// A freshly drawn, unconfirmed ray is discarded on X.
if(pick.kind!=='existing'&&pick.candidateId){{
drawings=drawings.filter(d=>d.id!==pick.candidateId);}}
selected=drawings.findIndex(d=>d.id===pick.setupId);
document.getElementById('suExit').value=pick.priorExit;
document.getElementById('suExitLine').value=pick.priorLine;
endExitPick();}}
function confirmExitPick(){{if(!exitPick||!exitPick.candidateId)return;
// Drawn candidate confirmed: one undo step back to pre-pick.
if(exitPick.kind!=='existing'&&exitPick.undoSnap)pushUndoSnapshot(exitPick.undoSnap);
// Check confirms either kind of ray: tapped existing or drawn.
document.getElementById('suExit').value=exitPick.kind;
document.getElementById('suExitLine').value=exitPick.candidateId;
document.getElementById('suSpec').style.display='none';
document.getElementById('suDone').textContent='';
selected=drawings.findIndex(d=>d.id===exitPick.setupId);
endExitPick();}}
document.getElementById('exitPickCancel').onclick=cancelExitPick;
document.getElementById('exitPickConfirm').onclick=confirmExitPick;
function selectAt(e,touch){{const now=Date.now();
const key=Math.round(e.clientX)+','+Math.round(e.clientY);
if(now-lastClick<350&&key===lastPlaceKey)return;lastClick=now;lastPlaceKey=key;
const a=anchorAt(e,touch);
if(exitPick&&exitPick.kind==='existing'){{const hit=hitDrawing(a,touch);
candidateIdx=(hit>=0&&drawings[hit].id!==exitPick.setupId)?hit:-1;exitPick.candidateId=candidateIdx>=0?drawings[candidateIdx].id:null;
syncExitPickBar();drawMids();return;}}
if(exitPick&&exitPick.candidateId)return; // drawn: check or X next
selected=hitDrawing(a,touch);
const m=document.getElementById('ctxMenu');
if(selected>=0){{m.style.display='block';
document.getElementById('ctxDelete').style.display='inline-flex';
document.getElementById('ctxMakeSetup').style.display='inline-flex';
document.getElementById('ctxRemoveAll').style.display='none';
document.getElementById('ctxResetView').style.display='none';
m.style.left=e.clientX+'px';m.style.top=Math.max(8,e.clientY-56)+'px';}}
else m.style.display='none';
drawMids();}}
// TV gestures (Tony Dec 18): one finger scrolls, long-press (450ms,
// still) gives an inspect cursor that follows the finger with the
// chart locked, pinch zooms (clamped 4..500 above; Tony Dec 20
// 2026 deep zoom, down to 4 candles on screen). Armed tool:
// touch-drag previews the anchor, release places it. Tap selects a
// drawing (trash menu); a moved touch is a scroll, never a tap.
chartEl2.addEventListener('pointerdown',e=>{{
startAxisWatch(e.pointerId);rsiSticky=null;
// Drawing aim owns the gesture: first, return (isolation).
if(drawAim){{drawDown(e);return;}}
const touch=e.pointerType==='touch';
if(touch){{pointers.set(e.pointerId,{{x:e.clientX,y:e.clientY}});touchActive=true;lastTouchAt=Date.now();
if(pointers.size>1){{pinching=true;if(lpTimer){{clearTimeout(lpTimer);lpTimer=null;}}
restoreDragBefore();
if(inspecting||glideDrag){{inspecting=false;glide=null;glideDrag=false;glideFrom=null;if(!sticky){{cursorX=cursorY=snapPrice=null;}}chartBaseline();drawMids();}}return;}}}}
if(e.pointerType==='mouse'&&e.button!==0)return;
const a=anchorAt(e,touch);
downInfo={{x:e.clientX,y:e.clientY,at:Date.now(),touch:touch,id:e.pointerId,moved:false}};
if(selected>=0&&(!exitPick||(exitPick.candidateId&&drawings[selected]&&drawings[selected].id===exitPick.candidateId))){{const d=drawings[selected];
const anchors=d.type==='h'?[['a',d.a]]:[['a',d.a],['b',d.b]];
for(const [k,an] of anchors){{const ax=chart.timeScale().logicalToCoordinate(an.idx),ay=candles.priceToCoordinate(an.price);
if(ax!==null&&ay!==null&&Math.hypot(ax-a.x,ay-a.y)<(touch?22:10)){{dragAnchor=k;
dragBefore={{drawingId:d.id,idx:selected,pointerId:e.pointerId,snap:undoSnapshot(),before:JSON.parse(JSON.stringify({{a:d.a,b:d.b||null}}))}};
e.preventDefault();e.stopPropagation();
chart.applyOptions({{handleScroll:false,handleScale:false}});
try{{chartEl2.setPointerCapture(e.pointerId);}}catch(_){{}}return;}}}}}}
if(touch){{if(armRayDrag(e,true))return;
glide=null;glideDrag=false;glideFrom=null;
if(sticky){{const gsx=chart.timeScale().logicalToCoordinate(sticky.logical??sticky.idx),gsy=candles.priceToCoordinate(sticky.price);
glideDrag=true;glideFrom={{x:e.clientX,y:e.clientY,sx:gsx,sy:gsy}};
chart.applyOptions({{handleScroll:false,handleScale:false}});}}
if(!sticky){{cursorX=cursorY=snapPrice=null;showOhlc(data[data.length-1]);}}drawMids();
const cx=e.clientX,cy=e.clientY,pid=e.pointerId;
if(!sticky&&!exitPick)lpTimer=setTimeout(()=>{{lpTimer=null;if(pinching||dragAnchor||rayDrag||drawAim||!downInfo||sticky||exitPick)return;
inspecting=true;glideDrag=false;glideFrom=null;document.getElementById('ctxMenu').style.display='none';
chart.applyOptions({{handleScroll:false,handleScale:false}});
try{{chartEl2.setPointerCapture(pid);}}catch(_){{}}
updateCursor({{clientX:cx,clientY:cy}},true);setSticky({{clientX:cx,clientY:cy}});drawMids();}},450);
return;}}
// Mouse press selects on down, then the same press can drag
// the ray body; a still click keeps the menu.
selectAt(e,false);
armRayDrag(e,false);}},true);
addEventListener('pointermove',e=>{{
if(drawAim){{drawMove(e);return;}}
const touch=e.pointerType==='touch';
if(touch&&pointers.has(e.pointerId))pointers.set(e.pointerId,{{x:e.clientX,y:e.clientY}});
if(downInfo&&e.pointerId===downInfo.id&&Math.hypot(e.clientX-downInfo.x,e.clientY-downInfo.y)>10){{
downInfo.moved=true;if(lpTimer){{clearTimeout(lpTimer);lpTimer=null;}}}}
if(touch&&glideDrag&&downInfo&&downInfo.moved&&!inspecting){{inspecting=true;glideDrag=false;if(glideFrom){{glideFrom.x=e.clientX;glideFrom.y=e.clientY;}}
if(lpTimer){{clearTimeout(lpTimer);lpTimer=null;}}
chart.applyOptions({{handleScroll:false,handleScale:false}});
try{{chartEl2.setPointerCapture(e.pointerId);}}catch(_){{}}}}
if(rayDrag&&e.pointerId===rayDrag.pointerId){{
if(Math.hypot(e.clientX-rayDrag.x0,e.clientY-rayDrag.y0)>10){{
rayDrag.moved=true;
document.getElementById('ctxMenu').style.display='none';}}
if(rayDrag.moved){{applyRayDrag(e);drawMids();}}return;}}
if(dragAnchor&&selected>=0&&dragBefore&&e.pointerId===dragBefore.pointerId){{const a=anchorAt(e,touch);
drawings[selected][dragAnchor]={{idx:a.idx,price:a.price,time:a.time}};
updateCursor(e,touch);drawMids();return;}}
if(touch&&inspecting){{let ev=e;
if(glideFrom&&glideFrom.sx!==null&&glideFrom.sy!==null){{const rect=chartEl2.getBoundingClientRect();
ev={{clientX:rect.left+glideFrom.sx+(e.clientX-glideFrom.x),clientY:rect.top+glideFrom.sy+(e.clientY-glideFrom.y)}};}}
updateCursor(ev,true);setSticky(ev);drawMids();return;}}
if(!touch){{ctrlDown=e.ctrlKey;
if(e.target.closest&&e.target.closest('#chart')&&!drawAim){{
const hit=hitDrawing(anchorAt(e,false),false);
chartEl2.style.cursor=hit>=0?(hit===selected?'move':'pointer'):'crosshair';
if(exitPick&&exitPick.kind==='existing'){{
const hid=(hit>=0&&drawings[hit].id!==exitPick.setupId)?drawings[hit].id:null;
if(hid!==pickHoverId){{pickHoverId=hid;drawMids();}}}}}}}}}});
function endPointer(e){{if(drawAim){{drawUp(e);return;}}
const touch=e.pointerType==='touch';glideDrag=false;glideFrom=null;
axisPointers.delete(e.pointerId);startAxisWatch();
if(touch){{pointers.delete(e.pointerId);lastTouchAt=Date.now();
if(pointers.size===0)touchActive=false;}}
if(lpTimer){{clearTimeout(lpTimer);lpTimer=null;}}
if(inspecting&&touch){{inspecting=false;chartBaseline();downInfo=null;drawMids();return;}}
if(rayDrag&&e.pointerId===rayDrag.pointerId){{const rd=rayDrag;rayDrag=null;
const d=drawings[rd.idx]&&drawings[rd.idx].id===rd.id?drawings[rd.idx]:null;
if(rd.moved&&d&&JSON.stringify({{a:d.a,b:d.b||null}})!==JSON.stringify(rd.before))
pushUndoSnapshot(rd.snap);
else if(!rd.moved&&touch&&e.type==='pointerup'&&Date.now()-rd.at<450)
selectAt(e,true);
chartBaseline();downInfo=null;drawMids();return;}}
if(dragAnchor&&dragBefore&&e.pointerId===dragBefore.pointerId){{
const d=drawings[dragBefore.idx]&&drawings[dragBefore.idx].id===dragBefore.drawingId?drawings[dragBefore.idx]:null;
if(d&&JSON.stringify({{a:d.a,b:d.b||null}})!==JSON.stringify(dragBefore.before))
pushUndoSnapshot(dragBefore.snap);
dragAnchor=null;dragBefore=null;chartBaseline();downInfo=null;drawMids();return;}}
if(pinching){{if(pointers.size===0)pinching=false;downInfo=null;return;}}
if(touch&&downInfo&&e.pointerId===downInfo.id)chartBaseline();
if(touch&&downInfo&&e.pointerId===downInfo.id&&e.type==='pointerup'){{
if(!downInfo.moved&&Date.now()-downInfo.at<450){{if(sticky){{const a=anchorAt(e,true);const sx=chart.timeScale().logicalToCoordinate(sticky.logical??sticky.idx),sy=candles.priceToCoordinate(sticky.price);if(sx!==null&&sy!==null&&Math.hypot(a.x-sx,a.y-sy)<28){{dismissSticky();}}else if(hitDrawing(a,true)>=0)selectAt(e,true);else glideTo(e);}}else selectAt(e,true);}}}}
downInfo=null;}}
addEventListener('pointerup',endPointer);
addEventListener('pointercancel',endPointer);
chartEl2.addEventListener('contextmenu',e=>{{
e.preventDefault();if(exitPick||drawAim)return;
if(Date.now()-lastTouchAt<1000)return; // long-press is inspect, not menu
const hit=hitDrawing(anchorAt(e,false),false);
if(hit>=0){{selected=hit;drawMids();}}
const m=document.getElementById('ctxMenu');m.style.display='block';
document.getElementById('ctxRemoveAll').textContent='Remove '+drawings.length+' drawing'+(drawings.length===1?'':'s');
document.getElementById('ctxDelete').style.display=hit>=0?'inline-flex':'none';
document.getElementById('ctxMakeSetup').style.display=hit>=0?'inline-flex':'none';
document.getElementById('ctxRemoveAll').style.display=hit>=0?'none':'block';
document.getElementById('ctxResetView').style.display='block';
m.style.left=e.clientX+'px';m.style.top=e.clientY+'px';}});
document.getElementById('ctxRemoveAll').onclick=()=>removeAllDrawings();
document.getElementById('ctxDelete').onclick=()=>deleteSelectedDrawing();
document.getElementById('ctxResetView').onclick=resetView;
// RSI lower pane (Tony Dec 24 2026, ADR rsi-pane). White Wilder
// RSI 14, yellow 14-bar SMA of it (Avg), no shading. Guides at
// 20/80 (grey dashed) and 50 (fainter) only. Its own canvas under
// the price chart, sharing that chart's time scale, so bars and
// cursor line up by construction. Gestures here pan, zoom and
// move the cursor; none of them selects or draws.
const RSI_PERIOD=14,RSI_AVG_PERIOD=14,RSI_MIN_LO=18,RSI_MAX_HI=82;
const RSI_COLOR='#ffffff',RSI_AVG_COLOR='#ffeb3b';
const RSI_GUIDES=[[20,'rgba(120,123,134,0.9)'],[50,'rgba(120,123,134,0.35)'],[80,'rgba(120,123,134,0.9)']];
// Wilder: simple-average seed over the first period, then
// avg=(avg*(period-1)+x)/period. Null until seeded.
function wilderRsi(closes,period){{const out=new Array(closes.length).fill(null);
if(closes.length<=period)return out;
let gain=0,loss=0;
const value=()=>loss===0?(gain===0?50:100):100-100/(1+gain/loss);
for(let i=1;i<=period;i++){{const ch=closes[i]-closes[i-1];
gain+=Math.max(ch,0)/period;loss+=Math.max(-ch,0)/period;}}
out[period]=value();
for(let i=period+1;i<closes.length;i++){{const ch=closes[i]-closes[i-1];
gain=(gain*(period-1)+Math.max(ch,0))/period;
loss=(loss*(period-1)+Math.max(-ch,0))/period;out[i]=value();}}
return out;}}
function smaOf(values,period){{const out=new Array(values.length).fill(null);
for(let i=period-1;i<values.length;i++){{let sum=0;
for(let k=i-period+1;k<=i;k++)sum=values[k]===null||sum===null?null:sum+values[k];
if(sum!==null)out[i]=sum/period;}}
return out;}}
// Autoscale always spans 18-82, so 20 and 80 stay on screen; it
// grows past them only when the visible lines do.
function rsiScale(values){{let lo=RSI_MIN_LO,hi=RSI_MAX_HI;
for(const v of values)if(v!==null&&v!==undefined){{lo=Math.min(lo,v-2);hi=Math.max(hi,v+2);}}
return{{lo:Math.max(0,lo),hi:Math.min(100,hi)}};}}
const rsiPane=document.getElementById('rsiPane'),rsiCanvas=document.getElementById('rsiCanvas');
let rsiOn=false,rsiAvgOn=true,rsiCollapsed=false;
// RSI / Avg / collapsed are remembered in this browser (the Space
// saves them server-side). Avg keeps its choice while RSI is off.
try{{const p=JSON.parse(localStorage.getItem('rsiPrefs')||'{{}}');
rsiOn=p.on===true;rsiAvgOn=p.avg!==false;rsiCollapsed=p.collapsed===true;}}catch(_){{}}
// Computed only while on. The live close is part of the key, so
// the forming candle's RSI follows any change to it.
let rsiVals=[],rsiAvgVals=[],rsiKey=null;
function ensureRsi(){{const n=data.length,key=datasetBarKey()+':'+(n?data[n-1].close:'');
if(rsiKey===key)return;rsiKey=key;
const warm=RSI_WARMUP[curTf]||[];
const full=wilderRsi(warm.concat(data.map(r=>r.close)),RSI_PERIOD);
rsiVals=full.slice(warm.length);rsiAvgVals=smaOf(full,RSI_AVG_PERIOD).slice(warm.length);}}
// Cursor in this pane: x on the bar slot like every cursor, y
// free. rsiPoint is the live pointer (client coords), rsiSticky
// the spot a touch cursor was left at (bar time + RSI value).
let rsiPoint=null,rsiSticky=null,rsiG={{k:'idle'}},rsiLp=null,rsiView=null;
const RSI_PAD=4;
function rsiY(v){{return RSI_PAD+(rsiView.hi-v)/(rsiView.hi-rsiView.lo)*(rsiView.h-2*RSI_PAD);}}
function rsiAtY(y){{return rsiView.hi-(y-RSI_PAD)/(rsiView.h-2*RSI_PAD)*(rsiView.hi-rsiView.lo);}}
function clearRsiCursor(){{rsiPoint=null;rsiSticky=null;cursorX=cursorY=snapPrice=null;hoverIdx=null;
lastOhlcT=null;showOhlc(sticky?data[sticky.idx]:data[data.length-1]);drawMids();}}
// Runs before the price pane paints, so its vertical line and date
// pill follow the RSI cursor; the price cursor row stays hidden.
function applyRsiCursor(){{if(!rsiOn||exitPick||drawAim)return;
if(rsiPoint){{const x=Math.max(0,rsiPoint.x-rsiPane.getBoundingClientRect().left);
hoverIdx=snapBarIdx(fractionalLogicalAt(Math.min(x,PW))??0);cursorX=slotX(x,hoverIdx);}}
else if(rsiSticky&&!mouseCursor&&!sticky){{hoverIdx=idxForTime(rsiSticky.time);cursorX=xAtLogical(hoverIdx);}}
else return;
cursorY=snapPrice=null;snapLabel='';showOhlc(data[hoverIdx]);}}
function rsiAxisPill(ctx,y,text,bg,fg){{ctx.font='12px system-ui';
ctx.fillStyle=bg;ctx.fillRect(PW,y-8.5,Math.ceil(ctx.measureText(text).width)+16,17);
ctx.fillStyle=fg;ctx.textAlign='left';ctx.textBaseline='middle';ctx.fillText(text,PW+10,y);}}
function paintRsi(){{if(!rsiOn||exitPick)return;ensureRsi();
const cursorUp=!drawAim&&cursorX!==null&&hoverIdx!==null;
// Values by the collapse icon only while a cursor is up.
document.getElementById('rsiLabels').style.display=cursorUp?'block':'none';
if(cursorUp){{const read=v=>v===null||v===undefined?'-':v.toFixed(2);
const a=document.getElementById('rsiLabelRsi'),b=document.getElementById('rsiLabelAvg');
a.style.color=RSI_COLOR;a.textContent='RSI '+read(rsiVals[hoverIdx]);
b.style.color=RSI_AVG_COLOR;b.textContent=rsiAvgOn?'Avg '+read(rsiAvgVals[hoverIdx]):'';}}
if(rsiCollapsed)return;
const dpr=window.devicePixelRatio||1,w=rsiPane.clientWidth,h=rsiPane.clientHeight;
const cw=Math.round(w*dpr),ch=Math.round(h*dpr);
if(rsiCanvas.width!==cw||rsiCanvas.height!==ch){{rsiCanvas.width=cw;rsiCanvas.height=ch;}}
rsiCanvas.style.width=w+'px';rsiCanvas.style.height=h+'px';
const ctx=rsiCanvas.getContext('2d');ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
const range=chart.timeScale().getVisibleLogicalRange();if(!range||h<=2*RSI_PAD)return;
const from=Math.max(0,Math.floor(range.from)-1),to=Math.min(data.length-1,Math.ceil(range.to)+1);
const lines=[[rsiVals,RSI_COLOR]];if(rsiAvgOn)lines.push([rsiAvgVals,RSI_AVG_COLOR]);
const visible=[];for(const [vals] of lines)for(let i=from;i<=to;i++)visible.push(vals[i]);
rsiView={{...rsiScale(visible),h:h}};
ctx.save();ctx.beginPath();ctx.rect(0,0,PW,h);ctx.clip();
ctx.lineWidth=1;ctx.setLineDash([4,4]);
for(const [level,color] of RSI_GUIDES){{const y=rsiY(level);
ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(PW,y);ctx.stroke();}}
ctx.setLineDash([]);ctx.lineWidth=1.5;
for(const [vals,color] of lines.slice().reverse()){{ctx.strokeStyle=color;ctx.beginPath();let pen=false;
for(let i=from;i<=to;i++){{const v=vals[i],x=v===null||v===undefined?null:chart.timeScale().logicalToCoordinate(i);
if(x===null){{pen=false;continue;}}
if(pen)ctx.lineTo(x,rsiY(v));else ctx.moveTo(x,rsiY(v));pen=true;}}
ctx.stroke();}}
let cy=null;
if(cursorUp){{ctx.lineWidth=1;ctx.setLineDash([4,4]);ctx.strokeStyle='rgba(255,255,255,0.35)';
ctx.beginPath();ctx.moveTo(cursorX,0);ctx.lineTo(cursorX,h);ctx.stroke();
if(rsiPoint)cy=rsiPoint.y-rsiPane.getBoundingClientRect().top-1;
else if(rsiSticky&&!mouseCursor&&!sticky)cy=rsiY(rsiSticky.value);
if(cy!==null){{cy=Math.max(0,Math.min(h,cy));
ctx.beginPath();ctx.moveTo(0,cy);ctx.lineTo(PW,cy);ctx.stroke();}}
ctx.setLineDash([]);}}
ctx.restore();
ctx.font='12px system-ui';ctx.textAlign='left';ctx.textBaseline='middle';ctx.fillStyle='#787b86';
for(const [level] of RSI_GUIDES)ctx.fillText(String(level),PW+10,Math.max(9,Math.min(h-9,rsiY(level))));
// Current values as axis pills, nudged apart when they collide.
const last=data.length-1,clampY=y=>Math.max(9,Math.min(h-9,y));
const pills=lines.filter(([vals])=>last>=0&&vals[last]!==null&&vals[last]!==undefined)
.map(([vals,color])=>({{v:vals[last],color:color,y:clampY(rsiY(vals[last]))}})).sort((a,b)=>a.y-b.y);
if(pills.length===2&&pills[1].y-pills[0].y<18){{
const mid=Math.max(18,Math.min(h-18,(pills[0].y+pills[1].y)/2));pills[0].y=mid-9;pills[1].y=mid+9;}}
for(const p of pills)rsiAxisPill(ctx,p.y,p.v.toFixed(2),p.color,'#000000');
if(cy!==null)rsiAxisPill(ctx,clampY(cy),rsiAtY(cy).toFixed(2),'{THEME['border']['hex']}','#ffffff');}}
function syncRsi(){{document.body.classList.toggle('rsi',rsiOn);
document.body.classList.toggle('rsiCollapsed',rsiOn&&rsiCollapsed);
document.getElementById('rsiToggle').checked=rsiOn;
document.getElementById('rsiAvgToggle').checked=rsiAvgOn;
document.getElementById('rsiAvgLabel').style.display=rsiOn?'':'none';
const fold=document.getElementById('rsiFold');
fold.setAttribute('aria-label',rsiCollapsed?'Expand RSI':'Collapse RSI');
fold.setAttribute('aria-expanded',String(!rsiCollapsed));
if(!rsiOn&&(rsiPoint||rsiSticky))clearRsiCursor();
try{{localStorage.setItem('rsiPrefs',JSON.stringify({{on:rsiOn,avg:rsiAvgOn,collapsed:rsiCollapsed}}));}}catch(_){{}}
resizeChart();drawMids();}}
document.getElementById('rsiToggle').onchange=e=>{{rsiOn=e.target.checked;syncRsi();}};
document.getElementById('rsiAvgToggle').onchange=e=>{{rsiAvgOn=e.target.checked;syncRsi();}};
document.getElementById('rsiFold').onclick=()=>{{rsiCollapsed=!rsiCollapsed;syncRsi();}};
// One gesture owner: drag pans, two fingers pinch (the aim-pinch
// math), long-press raises the cursor, dragging with it up glides
// it from where it was left, a still tap only dismisses it.
function rsiPanStart(e){{const r=chart.timeScale().getVisibleLogicalRange();
return r?{{k:'pan',id:e.pointerId,x0:e.clientX,from:r.from,to:r.to}}:{{k:'idle'}};}}
function rsiStopPress(){{if(rsiLp){{clearTimeout(rsiLp);rsiLp=null;}}}}
rsiPane.addEventListener('pointerdown',e=>{{if(e.target.closest('#rsiFold'))return;
const touch=e.pointerType==='touch';
if(!touch){{if(e.button===0){{rsiG=rsiPanStart(e);try{{rsiPane.setPointerCapture(e.pointerId);}}catch(_){{}}}}return;}}
pointers.set(e.pointerId,{{x:e.clientX,y:e.clientY}});touchActive=true;lastTouchAt=Date.now();
rsiStopPress();
if(pointers.size===2&&rsiG.k!=='idle'){{rsiKeepCursor();rsiG={{k:'pinch'}};beginAimPinch();return;}}
if(pointers.size>1)return;
rsiG={{k:'press',id:e.pointerId,x0:e.clientX,y0:e.clientY}};
const x=e.clientX,y=e.clientY;
if(!rsiSticky&&!rsiCollapsed&&!drawAim)rsiLp=setTimeout(()=>{{rsiLp=null;if(rsiG.k!=='press')return;
sticky=null;glide=null;rsiG={{k:'cursor',id:rsiG.id,dx:0,dy:0}};rsiPoint={{x:x,y:y}};drawMids();}},450);}});
rsiPane.addEventListener('pointermove',e=>{{const touch=e.pointerType==='touch';
if(touch){{if(!pointers.has(e.pointerId))return;
pointers.set(e.pointerId,{{x:e.clientX,y:e.clientY}});}}
else{{rsiPoint={{x:e.clientX,y:e.clientY}};mouseCursor=true;drawMids();}}
if(rsiG.k==='pinch'){{aimPinchMove(e);return;}}
if(e.pointerId!==rsiG.id)return;
if(rsiG.k==='press'){{if(Math.hypot(e.clientX-rsiG.x0,e.clientY-rsiG.y0)<=10)return;
rsiStopPress();
if(rsiSticky&&rsiView&&!rsiCollapsed&&!drawAim){{const rect=rsiPane.getBoundingClientRect();
const sx=xAtLogical(idxForTime(rsiSticky.time));
rsiG={{k:'cursor',id:e.pointerId,dx:rect.left+(sx??0)-e.clientX,dy:rect.top+1+rsiY(rsiSticky.value)-e.clientY}};}}
else rsiG=rsiPanStart(e);}}
if(rsiG.k==='cursor'){{const rect=rsiPane.getBoundingClientRect();
rsiPoint={{x:Math.max(rect.left,Math.min(rect.left+PW,e.clientX+rsiG.dx)),
y:Math.max(rect.top+1,Math.min(rect.bottom,e.clientY+rsiG.dy))}};drawMids();return;}}
if(rsiG.k==='pan'){{const shift=(rsiG.x0-e.clientX)/Math.max(1,PW)*(rsiG.to-rsiG.from);
chart.timeScale().setVisibleLogicalRange({{from:rsiG.from+shift,to:rsiG.to+shift}});drawMids();}}}});
// Leave a touch cursor where it is, as bar time + RSI value.
function rsiKeepCursor(){{if(rsiG.k!=='cursor'||!rsiPoint||!rsiView)return;
const rect=rsiPane.getBoundingClientRect();
const idx=snapBarIdx(fractionalLogicalAt(Math.max(0,Math.min(rsiPoint.x-rect.left,PW)))??0);
rsiSticky={{time:epochAtBarIdx(idx),value:rsiAtY(rsiPoint.y-rect.top-1)}};rsiPoint=null;}}
function rsiPointerEnd(e){{const touch=e.pointerType==='touch';rsiStopPress();
if(touch)pointers.delete(e.pointerId);
if(rsiG.k==='pinch'){{if(pointers.size===0){{rsiG={{k:'idle'}};aimPinch=null;}}return;}}
if(e.pointerId!==rsiG.id)return;
const g=rsiG;rsiKeepCursor();rsiG={{k:'idle'}};
if(g.k==='press'&&e.type==='pointerup'&&(rsiSticky||sticky)){{sticky=null;clearRsiCursor();}}
drawMids();}}
rsiPane.addEventListener('pointerup',rsiPointerEnd);
rsiPane.addEventListener('pointercancel',rsiPointerEnd);
rsiPane.addEventListener('pointerleave',e=>{{if(e.pointerType==='touch')return;
mouseCursor=false;clearRsiCursor();}});
rsiPane.addEventListener('contextmenu',e=>e.preventDefault());
// Make setup (Tony Dec 18): right-click/tap a drawing -> form ->
// copyable spec for Trade Assistant confirmation. Never creates a
// trade or setup itself; category/direction never default silently.
let setupDrawing=null;
function anchorKind(an){{
// Future anchor: no candle owns its levels, never borrow the live bar's.
if(data.length&&an.time>dataEpochs[data.length-1])return '?';
let best=null,bd=1e18;
for(const r of data){{const t=typeof r.time==='number'?r.time:Date.parse(r.time)/1000;
const dd=Math.abs(t-an.time);if(dd<bd){{bd=dd;best=r;}}}}
if(!best)return '?';
const levels=[['H',best.high],['L',best.low],['O',best.open],['C',best.close],['M',(best.open+best.close)/2]];
for(const [lab,pr] of levels)if(Math.abs(pr-an.price)<1e-9)return lab;
return '?';}}
function anchorLabel(d){{if(d.type==='h')return anchorKind(d.a)+' level';
const ka=anchorKind(d.a),kb=anchorKind(d.b);
const sign=d.b.price>d.a.price?'+':(d.b.price<d.a.price?'-':'');
return (ka===kb?ka:ka+'/'+kb)+sign;}}
function fmtAnchor(an){{const d=new Date(an.time*1000);
const pad=n=>String(n).padStart(2,'0');
const date=d.getUTCFullYear()+'-'+pad(d.getUTCMonth()+1)+'-'+pad(d.getUTCDate());
const time=pad(d.getUTCHours())+':'+pad(d.getUTCMinutes());
return (curTf==='1d'||curTf==='1w'?date:date+' '+time+' UTC')+' @ '+Number(an.price.toPrecision(8));}}
let setupCreatedBase=null;
// Expiry (Tony Dec 18 2026): backend max_wait is a duration from
// created ('2 days' / '2 weeks' / '2 months'), with a timeframe
// default when unset (1w 2 months, 1d 2 weeks, intraday 2 days).
// Quick chips set the duration directly; the calendar picker
// converts a picked date back to a whole-day duration from
// created, which is what the copy spec carries. Watching only:
// once live/in position a setup no longer expires.
function maxWaitDays(mw,tf){{if(mw){{const m=/^(\\d+)\\s*(day|week|month)/.exec(mw);
if(m)return Number(m[1])*(m[2]==='day'?1:m[2]==='week'?7:30);}}
return tf==='1w'?60:tf==='1d'?14:2;}}
function fmtMaxWait(days){{if(days%30===0)return (days/30)+(days===30?' month':' months');
if(days%7===0)return (days/7)+(days===7?' week':' weeks');
return days+(days===1?' day':' days');}}
// Hour/minute precision (Tony Dec 18 2026): a calendar pick keeps
// its exact time, so max_wait can be composite ('4 days 17 hours
// 5 minutes'); chips/defaults stay whole day/week/month.
function maxWaitMs(mw,tf){{if(mw){{let ms=0,hit=false;
for(const m of mw.matchAll(/(\\d+)\\s*(month|week|day|hour|minute)/g)){{hit=true;
ms+=Number(m[1])*{{month:2592000000,week:604800000,day:86400000,hour:3600000,minute:60000}}[m[2]];}}
if(hit)return ms;}}
return maxWaitDays(mw,tf)*86400000;}}
function fmtMaxWaitMs(ms){{const mins=Math.max(1,Math.round(ms/60000));
if(mins%43200===0)return fmtMaxWait(mins/1440);
if(mins%10080===0)return fmtMaxWait(mins/1440);
if(mins%1440===0)return fmtMaxWait(mins/1440);
const d=Math.floor(mins/1440),h=Math.floor(mins%1440/60),mi=mins%60,parts=[];
if(d)parts.push(d+(d===1?' day':' days'));
if(h)parts.push(h+(h===1?' hour':' hours'));
if(mi)parts.push(mi+(mi===1?' minute':' minutes'));
return parts.join(' ');}}
function expiryMs(createdAt,mw,tf){{return createdAt+maxWaitMs(mw,tf);}}
function fmtExpiry(ms){{return new Date(ms).toLocaleString('en-US',
{{timeZone:'America/Los_Angeles',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}})+' PT';}}
function fmtExpiryShort(ms){{return new Date(ms).toLocaleDateString('en-US',
{{timeZone:'America/Los_Angeles',month:'short',day:'numeric'}});}}
function toLocalInput(ms){{const d=new Date(ms),pad=n=>String(n).padStart(2,'0');
return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())+'T'+
pad(d.getHours())+':'+pad(d.getMinutes());}}
function syncExpiry(){{const mw=document.getElementById('suMaxWait').value;
const tf=document.getElementById('suTf').value||curTf;
const base=setupCreatedBase||Date.now(),exp=expiryMs(base,mw,tf);
document.getElementById('suExpiry').value=toLocalInput(exp);
document.getElementById('suExpiryHint').textContent=
(mw?'max_wait '+mw:'Default for '+tf+': max_wait '+fmtMaxWait(maxWaitDays('',tf)))+
' from created, expires '+fmtExpiry(exp)+'. Watching only; live setups do not expire.';}}
// TP/SL percent label (Tony Dec 21 2026): canonical shape
// "TP +2.9% H" / "SL -1.2%" / "TP" while TP/SL is moved on
// chart (Space pick left label ports this verbatim as
// pick.ts tpSlPickLabel; core has no TP/SL pick yet, so here
// it paints the percent beside the TP/SL form fields as they
// are typed). Percent is direction-adjusted from the entry
// reference (fill when live, else the entry line priced at
// the latest bar, line-limit buffer applied), one decimal
// max (+3% not +3.0%, zero unsigned). Snap letter (OHLC+M)
// only when snapped; percent only once a price is chosen
// (the centered blank cursor invents no percentage).
function fmtPctFromEntry(price,entryRef,direction){{if(!(price>0)||!(entryRef>0))return null;
let pct=(price/entryRef-1)*100;if(direction==='short')pct=-pct;
const rounded=Math.round(pct*10)/10;if(rounded===0)return '0%';
const text=Number.isInteger(rounded)?String(Math.abs(rounded)):Math.abs(rounded).toFixed(1);
return (rounded>0?'+':'-')+text+'%';}}
function tpSlPickLabel(field,price,entryRef,direction,snapLabel,chosen){{
const parts=[field.toUpperCase()];
if(chosen){{const pct=fmtPctFromEntry(price,entryRef,direction);if(pct)parts.push(pct);}}
if(/^[OHLCM]$/.test(snapLabel||''))parts.push(snapLabel);
return parts.join(' ');}}
function setupEntryRef(){{const fill=Number(document.getElementById('suEntry').value);
if(document.getElementById('suEntry').value.trim()!==''&&fill>0)return fill;
const d=setupDrawing;if(!d||!data.length)return null;
let linePrice=d.a.price;
if(d.type!=='h'&&d.b){{const slope=(Math.log(d.b.price)-Math.log(d.a.price))/(d.b.idx-d.a.idx||1);
linePrice=d.a.price*Math.exp(slope*(data.length-1-d.a.idx));}}
const buffer=document.getElementById('suTrigger').value==='line_limit'
?(document.getElementById('suDirection').value==='short'?0.997:1.003):1;
return linePrice>0?linePrice*buffer:null;}}
function syncTpSlPct(){{const ref=setupEntryRef();
const dir=document.getElementById('suDirection').value;
for(const [field,input,span] of [['tp','suTp','suTpPct'],['sl','suSl','suSlPct']]){{
const raw=document.getElementById(input).value.trim();
const pct=raw!==''?fmtPctFromEntry(Number(raw),ref,dir):null;
document.getElementById(span).textContent=pct||'';}}}}
function syncSetupSubfields(){{syncTpSlPct();const exit=document.getElementById('suExit').value;
// Confirmed exit ray summary; tapping the option again re-picks.
const exitD=drawings.find(x=>x.id===document.getElementById('suExitLine').value);
const showExitRay=(exit==='existing'||exit==='draw_t'||exit==='draw_h')&&exitD;
document.getElementById('suExitLineWrap').style.display=showExitRay?'block':'none';
if(showExitRay)document.getElementById('suExitLineText').textContent=
'Exit ray: '+(exitD.type==='h'?'Horizontal ray':'Trend ray')+' ('+anchorLabel(exitD)+') '+
(exitD.type==='h'?fmtAnchor(exitD.a):fmtAnchor(exitD.a)+' -> '+fmtAnchor(exitD.b));
document.getElementById('suExitPriceWrap').style.display=exit==='price'?'block':'none';
// Instrument polymorphic (Tony Dec 18 2026): Spot is quantity
// only, Futures is margin + leverage, neither picked shows
// neither (no silent default, like direction/category).
const inst=document.getElementById('suInstrument').value;
document.getElementById('suSizeWrap').style.display=inst==='spot'?'block':'none';
document.getElementById('suFutWrap').style.display=inst==='futures'?'block':'none';
syncExpiry();}}
// Segmented one-tap pickers (Tony Dec 18 2026): direction,
// trigger, trigger timeframe, category, instrument are
// side-by-side buttons, not dropdown pickers. The value still
// lives in the hidden input each group feeds, so readSetupForm
// and the no-silent-default rule (direction/category start
// unpicked) are unchanged; Long paints green, Short red.
function paintSegs(){{document.querySelectorAll('[data-seg]').forEach(b=>{{const on=
document.getElementById(b.dataset.seg).value===b.dataset.val;
b.setAttribute('aria-pressed',on);
b.style.background=on?(b.dataset.on||'#2962ff'):'#1e222d';
b.style.color=on?(b.dataset.oncolor||'#fff'):'#d1d4dc';
b.style.borderColor=on?(b.dataset.on||'#2962ff'):'#2a2e39';
b.style.fontWeight=on?'700':'400';}});
document.querySelectorAll('input[name="suExitRadio"]').forEach(r=>
r.checked=r.value===document.getElementById('suExit').value);}}
document.querySelectorAll('[data-seg]').forEach(b=>b.onclick=()=>{{
document.getElementById(b.dataset.seg).value=b.dataset.val;paintSegs();
document.getElementById('suSpec').style.display='none';
document.getElementById('suDone').textContent='';syncSetupSubfields();}});
// Exit trigger radios (Tony Dec 18 2026): cleaner than wrapping
// segmented buttons; same values, hidden #suExit still holds it.
// Existing/Draw options collapse the pane into pick-on-chart;
// tapping the already-picked option re-enters to change the ray.
document.querySelectorAll('input[name="suExitRadio"]').forEach(r=>{{
r.onclick=()=>{{if(document.getElementById('suExit').value===r.value&&
(r.value==='existing'||r.value==='draw_t'||r.value==='draw_h'))startExitPick(r.value);}};
r.onchange=()=>{{if(r.value==='existing'||r.value==='draw_t'||r.value==='draw_h'){{
startExitPick(r.value);return;}}
document.getElementById('suExit').value=r.value;paintSegs();
document.getElementById('suSpec').style.display='none';
document.getElementById('suDone').textContent='';syncSetupSubfields();}};}});
function openSetupForm(){{if(selected<0)return;setupDrawing=drawings[selected];
document.getElementById('ctxMenu').style.display='none';
const d=setupDrawing;
document.getElementById('setupTitle').textContent='Make setup: {symbol} '+(d.type==='h'?'horizontal ray':'trend ray')+' ('+anchorLabel(d)+')';
document.getElementById('setupAnchors').textContent='Line timeframe '+curTf+', log scale\\n'+
(d.type==='h'?fmtAnchor(d.a):fmtAnchor(d.a)+' -> '+fmtAnchor(d.b));
// Reopening a saved setup edits it (values are the saved setup, not
// a silent default); a new setup starts fresh every open.
const existing=setups.find(x=>x.drawingId===d.id);
document.getElementById('suDirection').value=existing?existing.direction:'';
document.getElementById('suTrigger').value=existing?existing.trigger:'';
document.getElementById('suTf').value=existing?existing.tf:'1d';
document.getElementById('suTp').value=existing&&existing.tp?existing.tp:'';
document.getElementById('suSl').value=existing&&existing.sl?existing.sl:'';
document.getElementById('suEntry').value=existing&&existing.entryPrice?existing.entryPrice:'';
document.getElementById('suExit').value=existing?(existing.exitDrawingId?'existing':
(existing.exitPrice?'price':'none')):'none';
document.getElementById('suExitLine').value=(existing&&existing.exitDrawingId)||'';
document.getElementById('suExitPrice').value=existing&&existing.exitPrice?existing.exitPrice:'';
document.getElementById('suInstrument').value=existing?(existing.instrument||'spot'):'';
document.getElementById('suSize').value=existing&&existing.size?existing.size:'';
document.getElementById('suMargin').value=existing&&existing.margin?existing.margin:'';
document.getElementById('suLeverage').value=existing&&existing.leverage?existing.leverage:'';
document.getElementById('suCategory').value=existing?existing.category:'';
setupCreatedBase=(existing&&existing.createdAt)||Date.now();
document.getElementById('suMaxWait').value=(existing&&existing.maxWait)||'';
document.getElementById('suError').textContent='';
document.getElementById('suDone').textContent=existing?'Saved setup on this line. Saving updates it; reanchoring the line updates it too.':'';
document.getElementById('suSpec').style.display='none';
paintSegs();syncSetupSubfields();
document.getElementById('setupPane').style.display='block';}}
function readSetupForm(){{const d=setupDrawing;if(!d)return null;
const v=id=>document.getElementById(id).value.trim();
const dir=v('suDirection'),trig=v('suTrigger'),tf=v('suTf'),tp=v('suTp'),sl=v('suSl');
const size=v('suSize'),cat=v('suCategory'),entry=v('suEntry');
// No status picker (Tony Dec 18 2026): system derives it. Entry
// price filled = live (in position), blank = watching.
const status=entry!==''?'live':'watching';
const inst=v('suInstrument'),margin=v('suMargin'),lev=v('suLeverage');
const exit=v('suExit'),exitLine=v('suExitLine'),exitPrice=v('suExitPrice');
const err=m=>{{document.getElementById('suError').textContent=m;return null;}};
if(!dir)return err('Pick a direction.');
if(!trig)return err('Pick Close or Limit.');
if(!cat)return err('Pick a category (thesis or reps).');
if(!inst)return err('Pick Spot or Futures.');
if(inst==='spot'&&!(Number(size)>0))return err('Quantity must be a number above 0.');
if(inst==='futures'&&!(Number(margin)>0))return err('Margin must be a number above 0.');
if(inst==='futures'&&!(Number(lev)>0))return err('Leverage must be a number above 0.');
if(tp!==''&&!(Number(tp)>0))return err('TP must be a number above 0, or blank for no TP.');
if(sl!==''&&!(Number(sl)>0))return err('SL must be a number above 0, or blank for no SL.');
if(entry!==''&&!(Number(entry)>0))return err('Entry price must be a number above 0, or blank for watching.');
if(exit==='existing'&&!exitLine)return err('Pick an existing exit ray on the chart.');
if((exit==='draw_t'||exit==='draw_h')&&!exitLine)return err('Draw the exit ray on the chart, or pick another exit.');
if(exit==='price'&&!(Number(exitPrice)>0))return err('Exit price must be a number above 0.');
document.getElementById('suError').textContent='';
const existing=setups.find(x=>x.drawingId===d.id);
const last=data[data.length-1];
return{{id:existing?existing.id:'s'+Date.now()+'-'+Math.random().toString(36).slice(2,8),
drawingId:d.id,direction:dir,trigger:trig,tf:tf,lineTf:curTf,
tp:tp===''?null:Number(tp),sl:sl===''?null:Number(sl),
instrument:inst,size:inst==='spot'?Number(size):null,
margin:inst==='futures'?Number(margin):null,
leverage:inst==='futures'?Number(lev):null,category:cat,
status:status,entryPrice:status==='live'?Number(entry):null,
entryTime:status==='live'?(existing&&existing.status==='live'&&existing.entryTime?existing.entryTime:
(typeof last.time==='number'?last.time:Date.parse(last.time)/1000)):null,
exitKind:exit,exitDrawingId:(exit==='existing'||exit==='draw_t'||exit==='draw_h')?exitLine:null,
exitPrice:exit==='price'?Number(exitPrice):null,
maxWait:v('suMaxWait')||null,
createdAt:(existing&&existing.createdAt)||setupCreatedBase||Date.now()}};}}
function buildSetupSpec(){{const su=readSetupForm();if(!su)return null;const d=setupDrawing;
const slope=d.type==='h'?'level':(d.b.price>d.a.price?'uptrend':(d.b.price<d.a.price?'downtrend':'level'));
const trigger=su.trigger==='line_limit'?'Limit, resting inside the '+slope+' (0.3% buffer)'
:'Close trigger, '+su.tf+' close '+(su.direction==='long'?'over':'under')+' '+slope;
const feed='{symbol}'.endsWith('USDT')?'BITUNIX:{symbol} (Bitunix spot)':'confirm chart feed';
const exitD=su.exitDrawingId?drawings.find(x=>x.id===su.exitDrawingId):null;
const exitText=exitD?'close '+(su.direction==='long'?'under':'over')+' exit line ('+
anchorLabel(exitD)+') '+(exitD.type==='h'?fmtAnchor(exitD.a):fmtAnchor(exitD.a)+' -> '+fmtAnchor(exitD.b))
:su.exitPrice?'close '+(su.direction==='long'?'under':'over')+' '+su.exitPrice
:(su.exitKind==='draw_t'||su.exitKind==='draw_h')?'draw new exit line on chart':'none';
return ['Make setup (confirm before creating):',
'{symbol} '+su.direction+', '+su.instrument+', '+su.category+', '+su.status,
'Trigger: '+trigger+' ('+anchorLabel(d)+')',
'Max wait: '+(su.maxWait||('default for '+su.tf+' ('+fmtMaxWait(maxWaitDays('',su.tf))+')'))+
' from created, expires '+fmtExpiry(expiryMs(su.createdAt,su.maxWait,su.tf)),
'Line: '+(d.type==='h'?'horizontal ray':'trend ray')+', log scale, line timeframe '+curTf,
'Anchors: '+(d.type==='h'?fmtAnchor(d.a):fmtAnchor(d.a)+' -> '+fmtAnchor(d.b)),
'Chart feed: '+feed,
'TP: '+(su.tp===null?'none':su.tp),
'Exit: '+exitText,
(su.instrument==='futures'?'Margin: '+su.margin+' USDT, leverage '+
su.leverage+'x (notional '+(su.margin*su.leverage)+' USDT)':'Quantity: '+su.size),
'Stop: '+(su.sl===null?'none':su.sl),
'Create via execution/create_setup.py with TPT_HOME set; setup file lands in $TPT_HOME/setups/<venue>/'].join('\\n');}}
for(const fid of ['suDirection','suTrigger','suTf','suTp','suSl','suEntry','suExit','suExitLine','suExitPrice','suSize','suMargin','suLeverage','suCategory'])
document.getElementById(fid).addEventListener('input',()=>{{
document.getElementById('suSpec').style.display='none';
document.getElementById('suDone').textContent='';syncSetupSubfields();}});
document.getElementById('suExpiry').addEventListener('change',e=>{{
const picked=new Date(e.target.value).getTime();if(!picked)return;
const base=setupCreatedBase||Date.now();
const waitMs=Math.max(60000,Math.round((picked-base)/60000)*60000);
document.getElementById('suMaxWait').value=fmtMaxWaitMs(waitMs);
paintSegs();syncExpiry();
document.getElementById('suSpec').style.display='none';
document.getElementById('suDone').textContent='';}});
document.getElementById('ctxMakeSetup').onclick=openSetupForm;
document.getElementById('suCancel').onclick=()=>{{
document.getElementById('setupPane').style.display='none';}};
document.getElementById('setupPane').onclick=e=>{{
if(e.target===e.currentTarget)e.currentTarget.style.display='none';}};
// Save setup: chart-local watching/live overlay only. It never
// places a trade; Trade Assistant confirmation stays separate.
document.getElementById('suSave').onclick=()=>{{const su=readSetupForm();if(!su)return;
const i=setups.findIndex(x=>x.drawingId===su.drawingId);
if(i>=0)setups[i]=su;else setups.push(su);
document.getElementById('setupPane').style.display='none';
drawMids();}};
document.getElementById('suCopy').onclick=async()=>{{const spec=buildSetupSpec();if(!spec)return;
const ta=document.getElementById('suSpec');ta.value=spec;ta.style.display='block';
try{{await navigator.clipboard.writeText(spec);
document.getElementById('suDone').textContent='Copied. Paste to Trade Assistant to confirm; nothing created yet.';}}
catch(_){{ta.select();document.execCommand('copy');
document.getElementById('suDone').textContent='Spec ready below. Paste to Trade Assistant to confirm; nothing created yet.';}}}};
document.addEventListener('click',e=>{{
if(!e.target.closest('#chart')&&!e.target.closest('#ctxMenu'))
document.getElementById('ctxMenu').style.display='none';}});
addEventListener('keydown',e=>{{if(e.key==='Control')ctrlDown=true;
const inField=e.target&&(e.target.tagName==='INPUT'||e.target.tagName==='TEXTAREA'||e.target.tagName==='SELECT');
const paneOpen=document.getElementById('setupPane').style.display==='block';
if(e.key==='Escape'&&exitPick)cancelExitPick();
else if(e.key==='Escape'&&drawAim)endDrawAim();
else if(e.key==='Escape'&&sticky)dismissSticky();
else if(e.key==='Escape'&&rsiSticky)clearRsiCursor();
// Typing search (Tony Dec 24 2026): with no text field focused and
// no pane open, a letter or digit opens the ticker search with it
// already typed; Enter takes the first result, Escape closes.
else if(/^[a-z0-9]$/i.test(e.key)&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!e.repeat&&!e.isComposing
&&!(inField&&!e.target.readOnly&&e.target.type!=='checkbox'&&e.target.type!=='radio')
&&!paneOpen&&!exitPick&&!drawAim&&pane.style.display!=='block'){{
e.preventDefault();openTickerPane(e.key.toUpperCase());}}
else if(!inField&&!paneOpen&&(e.key==='Delete'||e.key==='Backspace')&&selected>=0){{
e.preventDefault();deleteSelectedDrawing();}}
else if(!inField&&!paneOpen&&(e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'){{
e.preventDefault();if(!e.repeat){{if(e.shiftKey)redoDrawings();else undoDrawings();}}}}
else if(!inField&&!paneOpen&&(e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='y'){{
e.preventDefault();if(!e.repeat)redoDrawings();}}}});
addEventListener('keyup',e=>{{if(e.key==='Control')ctrlDown=false;}});
for(const el of [chartEl2,rsiPane])el.addEventListener('wheel',e=>{{
e.preventDefault();e.stopPropagation();const r=chart.timeScale().getVisibleLogicalRange();if(!r||!data.length)return;
const w=r.to-r.from;
const clampRange=(from,to)=>{{return{{from:from,to:to}};}};
if(e.shiftKey){{const pan=w*0.1*((e.deltaY||e.deltaX)>0?-1:1);
chart.timeScale().setVisibleLogicalRange(clampRange(r.from+pan,r.to+pan));return;}}
const nw=Math.max(4,Math.min(500,w*(e.deltaY>0?1.1:0.9)));
if(e.ctrlKey||ctrlDown){{const rect=document.getElementById('chart').getBoundingClientRect();
const logical=fractionalLogicalAt(e.clientX-rect.left);
const anchor=logical===null?r.to:Math.max(-0.5,Math.min(lastSlot()+0.5,logical));
const frac=(anchor-r.from)/w;const from=anchor-frac*nw;
chart.timeScale().setVisibleLogicalRange(clampRange(from,from+nw));return;}}
chart.timeScale().setVisibleLogicalRange({{from:r.to-nw,to:r.to}});}},{{passive:false,capture:true}});
chart.timeScale().subscribeVisibleTimeRangeChange(drawMids);
// OHLC readout (Tony Dec 18 2026): no M midpoint value up top;
// midpoint dots + OHLC/M anchor snap unchanged.
// No candle (future slot) blanks the readout, never borrows the
// live bar's values; nbsp keeps the desktop bar height.
function showOhlc(r){{if(!r){{lastOhlcT=null;document.getElementById('ohlc').innerHTML='&nbsp;';return;}}
if(r.time===lastOhlcT)return;lastOhlcT=r.time;const ch=r.close-r.open;
const pct=(ch/r.open*100).toFixed(2);const sign=ch>=0?'+':'';
const col=r.close>=r.open?'{THEME['candle_bull']['hex']}':'{THEME['candle_bear']['hex']}';
const v=x=>'<span style="color:'+col+'">'+x+'</span>';
document.getElementById('ohlc').innerHTML=
'O'+v(fmtPrice(r.open))+' H'+v(fmtPrice(r.high))+' L'+v(fmtPrice(r.low))+' C'+v(fmtPrice(r.close))+' '+v(sign+fmtPrice(ch)+' ('+sign+pct+'%)');}}
showOhlc(data[data.length-1]);
chart.subscribeCrosshairMove(p=>{{if(drawAim)return;if(touchActive||Date.now()-lastTouchAt<800)return;if(rsiPoint&&!(p&&p.point))return;mouseCursor=!!(p&&p.point);if(sticky&&!touchActive&&!(p&&p.point)){{hoverIdx=sticky.idx;lastOhlcT=null;showOhlc(data[sticky.idx]);drawMids();return;}}drawMids();
// Hover slot from the true fractional logical (p.logical is the
// library's ceil index), future slots included.
const pt=p&&p.point?p.point:null;
const frac=pt?fractionalLogicalAt(Math.min(pt.x,Math.max(0,OW-(window.__axisW||65)))):null;
snapPrice=null;hoverIdx=frac===null?null:snapBarIdx(frac);
const r=hoverIdx===null?null:data[hoverIdx];
showOhlc(pt?r:data[data.length-1]);
cursorY=pt?pt.y:null;cursorX=pt?(hoverIdx===null?pt.x:slotX(pt.x,hoverIdx)):null;
if(r&&!ctrlDown){{const levels=[['O',r.open],['H',r.high],['L',r.low],['C',r.close],['M',(r.open+r.close)/2]];
let best=null,bd=1e9;
for(const [lab,pr] of levels){{const y=candles.priceToCoordinate(pr);
if(y!==null&&Math.abs(y-p.point.y)<bd){{bd=Math.abs(y-p.point.y);best=[lab,pr];}}}}
if(best&&bd<14){{snapLabel=best[0];snapPrice=best[1];}}}}
drawMids();}});
document.getElementById('toggle').onchange=e=>{{on=e.target.checked;drawMids();}};
document.getElementById('openToggle').onchange=e=>{{openOn=e.target.checked;drawMids();}};
document.getElementById('fvgToggle').onchange=e=>{{fvgOn=e.target.checked;drawMids();}};document.getElementById('fvgInvToggle').onchange=e=>{{fvgInvOn=e.target.checked;drawMids();}};
document.getElementById('lineToggle').onchange=e=>{{lineOn=e.target.checked;drawMids();}};
document.getElementById('brokenToggle').onchange=e=>{{brokenOn=e.target.checked;drawMids();}};
document.getElementById('invToggle').onchange=e=>{{invOn=e.target.checked;drawMids();}};
document.getElementById('positionsToggle').onchange=e=>{{positionsOn=e.target.checked;drawMids();}};
document.getElementById('pnlToggle').onchange=e=>{{pnlOn=e.target.checked;drawMids();}};
// No loading text (Tony Dec 21 2026): fade is sufficient
// and clean. Switch and cold start show no Loading text,
// banner, or overlay; the switch fade below is the only
// transition signal. Error, stale-cache, and upstream
// notices still show in the Space port (error panel when
// nothing is painted, banner over a painted chart);
// history prepend stays silent. Static render preloads
// every TF, so its switch is synchronous.
// Switch fade (Tony Dec 21 2026): the instant swap felt
// jarring, so a TF switch dims the chart and eases back
// to full opacity; data is never delayed (static render
// preloads every TF, the swap stays synchronous) and
// prefers-reduced-motion skips the dim entirely. Tuned
// same day after BTC->LTC cached felt instant: the first
// 0.55/160ms fade cleared in the same paint it dimmed,
// so no frame ever showed the dim. Now the new chart
// paints immediately at 0.40, holds dimmed 150ms
// (transition delay, ~9 frames at 60fps), then fades in
// over 260ms; data paint is never held, only opacity.
// The Space port (perf.ts switchFade*) uses the same
// dim/hold/fade-in, plus a 110ms fade-out while a slow
// load is in flight over the previous chart.
const SWITCH_FADE_DIM_OPACITY=0.4,SWITCH_FADE_HOLD_MS=150,SWITCH_FADE_IN_MS=260;
function switchFadeIn(){{if(window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches)return;chartEl2.style.transition='none';chartEl2.style.opacity=String(SWITCH_FADE_DIM_OPACITY);void chartEl2.offsetWidth;requestAnimationFrame(()=>{{chartEl2.style.transition='opacity '+SWITCH_FADE_IN_MS+'ms ease-out '+SWITCH_FADE_HOLD_MS+'ms';chartEl2.style.opacity='1';}});}}
function loadTf(t){{if(t!==curTf)switchFadeIn();endDrawAim();rayDrag=null;dragAnchor=null;dragBefore=null;
const prevRange=chart.timeScale().getVisibleLogicalRange(),prevN=data.length;
curTf=t;const d=DATASETS[t];data=d.data;precomputeDataset();remapDrawings();fvgBoxes=d.fvg;
trendLines=d.lines;openLevels=d.opens;LINE_COLOR=d.color;setBars();
if(sticky&&sticky.time){{const best=idxForTime(sticky.time);sticky.idx=best;sticky.logical=best;}}document.querySelectorAll('.tfBtn').forEach(b=>b.classList.toggle('active',b.dataset.tf===t));
lastOhlcT=null;showOhlc(sticky?data[sticky.idx]:data[data.length-1]);
// TF switch preserves visible bar count + right offset (Tony Dec 18)
if(prevRange&&prevN){{const w=Math.max(4,Math.min(500,prevRange.to-prevRange.from));
const to=data.length+(prevRange.to-prevN);
chart.timeScale().setVisibleLogicalRange({{from:to-w,to:to}});}}
else initialRange();drawMids();}}
document.querySelectorAll('.tfBtn').forEach(b=>{{b.classList.toggle('active',b.dataset.tf===curTf);b.onclick=()=>loadTf(b.dataset.tf);}});
// Slide-to-pick (Tony Dec 24 2026, ADR slide-to-pick; port of the
// Space quickswitch.ts). Press the ticker or a timeframe button,
// a column rises above the thumb, slide to a row, release to
// switch once. A tap stays a tap, sliding away cancels, release on
// the current row changes nothing. Rows are bottom-to-top, index 0
// nearest the thumb. The qs* functions are pure transitions; the
// wiring below them owns geometry, painting, and effects.
const QS_SLIDE_PX=10,QS_HOLD_MS=250,QS_ROW_H=48,QS_X_SLACK_PX=28,QS_TOP_OVERSHOOT_PX=28;
const qsTfRows=tfs=>['1w','1d','4h','1h','30m'].filter(t=>tfs.includes(t))
.map(t=>({{value:t,label:t}}));
// Favorite #1 nearest the thumb, All tickers (search) on top.
const qsTickerRows=favs=>favs.map(f=>({{value:f,label:f.replace(/USDT$/,'')}}))
.concat({{value:null,label:'All tickers'}});
function qsRowAt(geom,x,y){{if(!Number.isFinite(x)||!Number.isFinite(y))return null;
if(x<geom.left-QS_X_SLACK_PX||x>geom.right+QS_X_SLACK_PX)return null;
const up=geom.bottom-y;if(up<0)return null;
const idx=Math.floor(up/geom.rowH);if(idx<geom.count)return idx;
return up<=geom.count*geom.rowH+QS_TOP_OVERSHOOT_PX?geom.count-1:null;}}
function qsDown(g,ev){{if(!ev.touch||g.k!=='idle')return{{g:g,effect:'ignore'}};
const at={{id:ev.id,y0:ev.y,t0:ev.now}};
return ev.guard!=='none'?{{g:{{k:'blocked',...at,guard:ev.guard,attempted:false}},effect:'blocked'}}
:{{g:{{k:'pressed',...at}},effect:'pressed'}};}}
// A slide attempted under a guard: only drawing says why, once.
function qsAttempt(g){{if(g.attempted)return{{g:g,effect:'ignore'}};
return{{g:{{...g,attempted:true}},effect:g.guard==='drawing'?'notice-drawing':'ignore'}};}}
function qsMove(g,ev){{if(g.k==='idle'||ev.id!==g.id)return{{g:g,effect:'ignore'}};
const slid=g.y0-ev.y>=QS_SLIDE_PX;
if(g.k==='blocked')return slid?qsAttempt(g):{{g:g,effect:'ignore'}};
if(g.k==='pressed'&&!slid)return{{g:g,effect:'ignore'}};
const highlight=qsRowAt(ev.geom,ev.x,ev.y);
if(g.k==='pressed')return{{g:{{k:'open',id:g.id,y0:g.y0,highlight:highlight,slid:true}},effect:'open'}};
const latched=g.slid||slid||highlight!==null;
if(highlight===g.highlight&&latched===g.slid)return{{g:g,effect:'ignore'}};
return{{g:{{...g,highlight:highlight,slid:latched}},effect:'highlight'}};}}
// Holding opens too. While drawing it is a slide attempt, but only
// after the full hold, so a plain tap still works mid-drawing.
function qsHold(g,ev){{if((g.k!=='pressed'&&g.k!=='blocked')||ev.now-g.t0<QS_HOLD_MS)return{{g:g,effect:'ignore'}};
if(g.k==='blocked')return g.guard==='drawing'?qsAttempt(g):{{g:g,effect:'ignore'}};
const highlight=qsRowAt(ev.geom,ev.x,ev.y);
return{{g:{{k:'open',id:g.id,y0:g.y0,highlight:highlight,slid:highlight!==null}},effect:'open'}};}}
// tap: the control's own click runs. choose: switch once. keep and
// cancel change nothing. The release point decides, not the last move.
function qsUp(g,ev){{if(g.k==='idle'||ev.id!==g.id)return{{g:g,effect:'ignore',index:null,suppressClick:false}};
const done=(effect,index)=>({{g:{{k:'idle'}},effect:effect,index:index,suppressClick:effect!=='tap'}});
if(ev.lost)return done('cancel',null);
if(g.k==='pressed')return done('tap',null);
if(g.k==='blocked')return done(g.attempted?'cancel':'tap',null);
const index=qsRowAt(ev.geom,ev.x,ev.y);
if(index!==null)return done(index===ev.current?'keep':'choose',index);
return done(g.slid?'cancel':'tap',null);}}
// Slide wiring, phone layout only. Exit picking hides the bar; the
// guard covers a press that lands anyway.
if(MOBILE){{let qsG={{k:'idle'}},qsKind='tf',qsRows=[],qsGeom=null,qsPos={{x:0,y:0}},qsTimer=null,qsSwallow=null;
const col=document.getElementById('qsCol'),rowsEl=document.getElementById('qsRows'),
nameEl=document.getElementById('qsName'),hint=document.getElementById('qsHint');
const currentRow=()=>qsRows.findIndex(r=>r.value===(qsKind==='tf'?curTf:shownTicker));
const dismissHint=()=>{{if(hint.style.display!=='flex')return;hint.style.display='none';
try{{localStorage.setItem('chart.qsHintSeen','1');}}catch(_){{}}}};
const paint=()=>{{if(qsG.k!=='open'){{col.style.display='none';return;}}
const cur=currentRow(),n=qsRows.length;
rowsEl.textContent='';
for(let i=n-1;i>=0;i--){{const r=document.createElement('div');
r.className='qsRow'+(qsRows[i].value===null?' all':'')+(i===cur?' current':'')+(i===qsG.highlight?' hot':'');
r.style.height=QS_ROW_H+'px';r.textContent=qsRows[i].label;rowsEl.appendChild(r);}}
nameEl.textContent=qsG.highlight===null?'':qsRows[qsG.highlight].label;
if(qsG.highlight!==null)nameEl.style.top=(n-1-qsG.highlight)*QS_ROW_H+QS_ROW_H/2-18+'px';
col.style.left=qsGeom.left+'px';col.style.width=qsGeom.right-qsGeom.left+'px';
col.style.top=qsGeom.bottom-n*QS_ROW_H+'px';col.style.display='block';}};
const apply=r=>{{qsG=r.g;
if(r.effect==='open'){{document.getElementById('inds').classList.remove('open');dismissHint();}}
if(r.effect==='open'||r.effect==='highlight')paint();
else if(r.effect==='notice-drawing'){{lastOhlcT=null;
document.getElementById('ohlc').textContent='Finish or cancel the drawing first.';}}}};
const finish=swallow=>{{qsG={{k:'idle'}};clearTimeout(qsTimer);paint();if(swallow)qsSwallow=qsKind;}};
const interrupt=()=>{{if(qsG.k!=='idle')finish(true);}};
const down=(e,kind)=>{{if(qsSwallow===kind)qsSwallow=null;
if(e.pointerType!=='touch'||qsG.k!=='idle')return;
const guard=exitPick?'picking':drawAim?'drawing':pointers.size>0||touchActive?'chart-busy':'none';
qsKind=kind;qsRows=kind==='tf'?qsTfRows(Object.keys(DATASETS)):qsTickerRows(FAVORITES);
const rect=e.currentTarget.getBoundingClientRect(),left=Math.max(4,rect.left-8);
qsGeom={{left:left,right:left+Math.max(kind==='tf'?84:132,rect.width+16),
bottom:rect.top-8,rowH:QS_ROW_H,count:qsRows.length}};
qsPos={{x:e.clientX,y:e.clientY}};
apply(qsDown(qsG,{{id:e.pointerId,touch:true,...qsPos,now:performance.now(),guard:guard}}));
try{{e.currentTarget.setPointerCapture(e.pointerId);}}catch(_){{}}
clearTimeout(qsTimer);
qsTimer=setTimeout(()=>apply(qsHold(qsG,{{...qsPos,now:performance.now(),geom:qsGeom}})),QS_HOLD_MS+5);}};
const up=e=>{{if(qsG.k==='idle')return;
const r=qsUp(qsG,{{id:e.pointerId,x:e.clientX,y:e.clientY,geom:qsGeom,current:currentRow(),lost:e.type==='pointercancel'}});
if(r.effect==='ignore')return;
finish(r.suppressClick);
if(r.effect!=='choose')return;
const v=qsRows[r.index].value;
if(qsKind==='tf')loadTf(v);else if(v===null)openTickerPane('');else chooseTicker(v);}};
const controls=[[document.getElementById('tickerSearch'),'ticker'],
...[...document.querySelectorAll('.tfBtn')].map(b=>[b,'tf'])];
for(const [el,kind] of controls){{el.addEventListener('pointerdown',e=>down(e,kind));
el.addEventListener('contextmenu',e=>e.preventDefault());}}
addEventListener('pointermove',e=>{{if(qsG.k==='idle'||e.pointerId!==qsG.id)return;
qsPos={{x:e.clientX,y:e.clientY}};apply(qsMove(qsG,{{id:e.pointerId,...qsPos,geom:qsGeom}}));}});
addEventListener('pointerup',up);addEventListener('pointercancel',up);
// The click that follows a slide never reaches the control.
document.getElementById('bar').addEventListener('click',e=>{{
const kind=e.target.id==='tickerSearch'?'ticker':e.target.closest('.tfBtn')?'tf':null;
if(kind&&kind===qsSwallow){{qsSwallow=null;e.preventDefault();e.stopPropagation();}}}},true);
// Second finger anywhere, app hidden, rotation: cancel.
addEventListener('pointerdown',e=>{{if(qsG.k!=='idle'&&e.pointerId!==qsG.id)interrupt();}},true);
document.addEventListener('visibilitychange',()=>{{if(document.visibilityState==='hidden')interrupt();}});
for(const t of ['pagehide','resize','orientationchange'])addEventListener(t,interrupt);
// One-time hint: until the first slide opens, or 8s shown.
let seen=false;try{{seen=localStorage.getItem('chart.qsHintSeen')==='1';}}catch(_){{}}
if(!seen){{hint.style.display='flex';setTimeout(dismissHint,8000);}}}}
function initialRange(){{chart.timeScale().setVisibleLogicalRange(resetViewRange());updateToCurrentBtn();}}
syncRsi();initialRange();
chartEl2.ondblclick=()=>startAxisWatch();
new ResizeObserver(()=>{{resizeChart();drawMids();}}).observe(document.body);
drawMids();
</script></body></html>"""
if __name__=='__main__':
    symbol=sys.argv[1] if len(sys.argv)>1 else 'ETHUSDT'
    tf=sys.argv[2] if len(sys.argv)>2 else '1d,4h'
    limit=int(sys.argv[3]) if len(sys.argv)>3 else 90
    out=sys.argv[4] if len(sys.argv)>4 else default_out_path(symbol,tf)
    tfs=tf.split(',')
    datasets={t:with_live(symbol,t,candles(symbol,t,limit)) for t in tfs}
    rows=datasets[tfs[0]]
    try:
        cat=catalog()
        entries=cat['entries']
        precision=price_precision(symbol,rows[-1]['close'],cat)
    except Exception as e:
        print('catalog unavailable, Favorites-only pane:',e,file=sys.stderr)
        entries=None;precision=None
    rsi_warm={}
    for t in tfs:
        try: rsi_warm[t]=rsi_warmup(symbol,t,datasets[t])
        except Exception as e:
            print(f'RSI warmup unavailable for {t}, seeding from drawn bars:',e,file=sys.stderr)
    os.makedirs(os.path.dirname(out),exist_ok=True)
    open(out,'w').write(render(symbol,tfs[0],rows,datasets,
                               catalog_entries=entries,precision=precision,
                               tpt_overlay=tpt_overlay_payload(symbol),
                               rsi_warm=rsi_warm))
    print(out,len(rows),'candles',rows[0]['time'],'to',rows[-1]['time'])
