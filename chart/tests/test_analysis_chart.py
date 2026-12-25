# Engine tests for chart/core/analysis_chart.py. Client behavior
# lives in chart/tests/app_*.test.ts and the client module tests
# (Phase 1 render() migration, Dec 25 2026); the old render() /
# standalone-page assertions were deleted with render() itself
# under Tony's approved obsolete list (chart/docs/adr/
# render-removal.md). What stays here is engine-only.
import sys,os
CORE=os.path.join(os.path.dirname(__file__),'..','core')
sys.path.insert(0,CORE)
import analysis_chart as ac
rows=[{'time':'2026-12-01','open':100,'high':110,'low':99,'close':108},
{'time':'2026-12-02','open':109,'high':120,'low':108,'close':118},
{'time':'2026-12-03','open':119,'high':125,'low':115,'close':122}]
def test_fvg_after_third():
    assert len(ac.fvgs(rows))==1
    assert ac.fvgs(rows,closed=2)==[]
    live=rows+[{'time':'2026-12-04','open':90,'high':95,'low':88,'close':92}]
    assert ac.fvgs(live,closed=3)[0]['mitigated'] is False
def test_open_idx():
    big=[dict(r) for r in rows];big[0]['close']=103
    assert all('idx' in o for o in ac.open_levels(big))
def test_open_levels_equal_open_engulf():
    # Tony Dec 19 2026: BTC Dec 17 engulf had no open tick. Body
    # 1.82% (< 2.5%) and open 44040.66 exactly equaled Dec 16 close
    # (continuous feed: open always equals prior close), so the
    # strict open<prev-close engulf test never fired on any bar.
    # Equal open counts, both directions; a small body that does
    # not close past the prior open still does not qualify.
    def bar(t,o,c): return {'time':t,'open':o,'high':max(o,c),'low':min(o,c),'close':c}
    bull=[bar('2026-12-16',100,99),bar('2026-12-17',99,100.5),
          bar('2026-12-18',100.5,100.2),bar('2026-12-19',100.2,100.4)]
    assert [o['price'] for o in ac.open_levels(bull)]==[99]
    bear=[bar('2026-12-16',100,101),bar('2026-12-17',101,99.5),
          bar('2026-12-18',99.5,99.8),bar('2026-12-19',99.8,99.6)]
    assert [o['price'] for o in ac.open_levels(bear)]==[101]
    small=[bar('2026-12-16',100,99),bar('2026-12-17',99,99.5),
           bar('2026-12-18',99.5,99.3),bar('2026-12-19',99.3,99.4)]
    assert ac.open_levels(small)==[]
def test_theme_objects():
    import json
    t=json.load(open(os.path.join(CORE,'theme.json')))
    assert all(isinstance(v,dict) and 'hex' in v and 'opacity' in v for v in t.values())
    assert t['midpoint_bear']['hex']=='#FF8A65'
def test_fixture_invariants():
    import json
    d=json.load(open(os.path.join(os.path.dirname(__file__),'fixtures/eth-1d4h-20261218.json')))
    rows=d['1d']['data']
    big=[r for r in rows if r['time']=='2026-12-04'][0]
    mid=(big['open']+big['close'])/2
    assert abs(mid-1514.425)<0.01, mid

def test_favorites_and_dataset():
    # Core owns Favorites and dataset construction; Space consumes both.
    assert ac.FAVORITES==['BTCUSDT','ETHUSDT','LTCUSDT','XRPUSDT','MES1!']
    ds=ac.dataset('1d',rows)
    assert set(ds)=={'data','fvg','lines','opens','color',
        'computedIndicators','barKey'} and ds['data'] is rows
    assert ds['computedIndicators']==['fvg','opens']  # trends off by default

def test_watchlist_stub():
    # Per-user stub until W1: everyone gets the starting five, as
    # a copy. Shared chart payloads never carry the list.
    five=['BTCUSDT','ETHUSDT','LTCUSDT','XRPUSDT','MES1!']
    assert ac.watchlist()==five and ac.watchlist('someone')==five
    ac.watchlist().append('SOLUSDT')
    assert ac.watchlist()==five and ac.FAVORITES==five
    orig=(ac.candles,ac.with_live,ac.price_precision)
    older=[{'time':'2026-11-30','open':99,'high':101,'low':98,'close':100}]
    try:
        ac.with_live=lambda symbol,tf,r: r
        ac.price_precision=lambda *a,**k: 2
        ac.candles=lambda *a,**k: rows
        chart=ac.chart_payload('BTCUSDT','1d',180)
        ac.candles=lambda *a,**k: older
        hist=ac.history_payload('BTCUSDT','1d',ac.candle_epoch(rows[0]),rows)
    finally: ac.candles,ac.with_live,ac.price_precision=orig
    assert set(chart)=={'dataset','theme','precision'}
    assert set(hist)=={'dataset','theme','precision','history'}
    assert hist['history']['added']==1

def test_catalog_search_precision():
    # All Bitunix tickers (Dec 20 2026): futures OPEN + spot open
    # merge, spot precision wins, futures-only stays honest,
    # Favorites pinned, tiny prices keep decimals, stale cache
    # serves when the fetch fails. Network faked at _get_json.
    import json,tempfile
    fut={'data':[
        {'symbol':'BTCUSDT','base':'BTC','quote':'USDT','quotePrecision':1,'symbolStatus':'OPEN'},
        {'symbol':'BTCUSDC','base':'BTC','quote':'USDC','quotePrecision':1,'symbolStatus':'OPEN'},
        {'symbol':'1000PEPEUSDT','base':'1000PEPE','quote':'USDT','quotePrecision':7,'symbolStatus':'OPEN'},
        {'symbol':'DEADUSDT','base':'DEAD','quote':'USDT','quotePrecision':2,'symbolStatus':'STOP'}]}
    spot={'data':[
        {'symbol':'btcusdt','base':'BTC','quote':'USDT','quotePrecision':2,'isOpen':1,'fullName':'Bitcoin'},
        {'symbol':'pepeusdt','base':'PEPE','quote':'USDT','quotePrecision':10,'isOpen':1,'fullName':'Pepe'},
        {'symbol':'goneusdt','base':'GONE','quote':'USDT','quotePrecision':2,'isOpen':0,'fullName':'Gone'}]}
    orig=ac._get_json
    ac._get_json=lambda u: fut if 'fapi' in u else spot
    try:
        entries,error=ac.fetch_catalog()
        assert error is None
        by={e['symbol']:e for e in entries}
        assert set(by)=={'BTCUSDT','BTCUSDC','1000PEPEUSDT','PEPEUSDT'}
        assert by['BTCUSDT']['precision']==2 and by['BTCUSDT']['spot']
        assert by['BTCUSDT']['futures'] and by['BTCUSDT']['name']=='Bitcoin'
        assert by['1000PEPEUSDT']['futures'] and not by['1000PEPEUSDT']['spot']
        assert by['PEPEUSDT']['precision']==10 and not by['PEPEUSDT']['futures']
        cat={'entries':entries,'favorites':ac.FAVORITES,'asOf':'t',
             'stale':False,'error':None,'count':len(entries)}
        # Empty query: pinned Favorites, MES1! synthetic entry.
        favs=ac.search_catalog('',cat=cat)['results']
        assert [f['symbol'] for f in favs]==ac.FAVORITES
        assert favs[-1]['name']=='Micro E-mini S&P 500'
        # Bare base: spot USDT exact first, then USDC.
        assert [r['symbol'] for r in ac.search_catalog('btc',cat=cat)['results']]==['BTCUSDT','BTCUSDC']
        # PEPE spot beats 1000PEPE futures-only; name search works.
        assert [r['symbol'] for r in ac.search_catalog('pepe',cat=cat)['results']]==['PEPEUSDT','1000PEPEUSDT']
        assert ac.search_catalog('bitcoin',cat=cat)['results'][0]['symbol']=='BTCUSDT'
        assert ac.search_catalog('mes',cat=cat)['results'][0]['symbol']=='MES1!'
        assert ac.search_catalog('zzzz',cat=cat)['results']==[]
        assert ac.price_precision('PEPEUSDT',cat=cat)==10
        assert ac.fmt_price(0.0000040238,10)=='0.0000040238'
        assert ac.derive_precision(46525.66)==2
        assert ac.derive_precision(0.000004)==9
        # Cache: fresh serves without fetch; stale + fetch failure
        # serves stale labeled; partial fetch keeps fuller cache.
        path=os.path.join(tempfile.mkdtemp(),'catalog.json')
        fresh=ac.catalog(path=path)
        assert fresh['count']==4 and not fresh['stale']
        ac._get_json=lambda u: (_ for _ in ()).throw(OSError('down'))
        assert ac.catalog(path=path)['count']==4  # fresh cache, no fetch
        d=json.load(open(path));d['fetchedAt']=0;json.dump(d,open(path,'w'))
        stale=ac.catalog(path=path)
        assert stale['stale'] and stale['count']==4 and 'down' in stale['error']
        ac._get_json=lambda u: spot if 'openapi' in u else (_ for _ in ()).throw(OSError('fapi down'))
        partial=ac.catalog(path=path)
        assert partial['stale'] and partial['count']==4  # fuller cache kept
        # No cache + both down raises honestly.
        ac._get_json=lambda u: (_ for _ in ()).throw(OSError('down'))
        try:
            ac.catalog(path=os.path.join(tempfile.mkdtemp(),'catalog.json'))
            assert False
        except ValueError as e:
            assert 'ticker catalog' in str(e)
    finally:
        ac._get_json=orig
    # Render: precision + fmtPrice + search pane embedded.

def test_live_candle_first_30m():
    # First 30m of a new period: forming 30m bar absent from Bitunix
    # history, so with_live synthesizes the live candle flat at the
    # last closed close instead of rendering no new candle at all.
    import datetime
    now=datetime.datetime.now(datetime.timezone.utc)
    start=int(now.timestamp()//86400*86400)
    yday=(now-datetime.timedelta(days=1)).date().isoformat()
    closed=[{'time':yday,'open':1400,'high':1550,'low':1400,'close':1516.03}]
    orig=ac.candles
    seen=[]
    def fake(s,tf,l):
        seen.append((tf,l))
        return [{'time':start-1800,'open':1518.18,'high':1521.32,'low':1515.54,'close':1516.03}]
    ac.candles=fake
    try:
        out=ac.with_live('ETHUSDT','1d',closed)
    finally:
        ac.candles=orig
    assert len(out)==2 and out[-1]['time']==now.date().isoformat()
    assert out[-1]['open']==out[-1]['high']==out[-1]['low']==out[-1]['close']==1516.03
    # Switch speed: sub-fetch sized to the elapsed period
    # (1d <= 50 bars), never the old fixed 100.
    assert seen and seen[0][0]=='30m' and 2<=seen[0][1]<=50

def test_live_tick_minimal():
    # 5s tick (Tony Dec 20 2026): last price only, no bar history;
    # reconcile adds exactly one closed 30m bar for exact high/low.
    import io,json
    seen=[]
    def fake_urlopen(req,timeout=None):
        seen.append(req.full_url)
        return io.BytesIO(json.dumps({'code':'0','data':'46521.06','success':True}).encode())
    orig_open,orig_candles=ac.urllib.request.urlopen,ac.candles
    ac.urllib.request.urlopen=fake_urlopen
    ac.candles=lambda s,tf,l:[{'time':1,'open':1,'high':2,'low':0.5,'close':1.5}] if (tf,l)==('30m',1) else (_ for _ in ()).throw(AssertionError((tf,l)))
    try:
        assert ac.live_tick('BTCUSDT')=={'price':46521.06,'sub':None}
        tick=ac.live_tick('BTCUSDT',reconcile=True)
        assert tick['price']==46521.06 and tick['sub']['high']==2
        assert seen==['https://openapi.bitunix.com/api/spot/v1/market/last_price?symbol=BTCUSDT']*2
        ac.urllib.request.urlopen=lambda req,timeout=None: io.BytesIO(b'{"code":"0","data":null}')
        try:
            ac.last_price('MES1!');assert False
        except ValueError as e:
            assert 'no last price for MES1!' in str(e)
    finally:
        ac.urllib.request.urlopen,ac.candles=orig_open,orig_candles

def test_prices_batched():
    # Epic 3.4: many last prices in one process. One bad symbol is
    # None and never blocks the rest; one overall deadline.
    import threading,time
    lock=threading.Lock()
    syms=[f'S{i}USDT' for i in range(20)]
    calls=[]
    def fake(s):
        with lock: calls.append(s)
        return float(s[1:-4])+1
    got=ac.prices(syms+[syms[0]],fetch=fake)
    assert got=={s:i+1.0 for i,s in enumerate(syms)}
    assert sorted(calls)==sorted(syms)  # duplicate fetched once
    assert ac.prices([],fetch=fake)=={}
    # Raise / zero / negative / NaN / None are None, rest present;
    # MES1! is not a Bitunix symbol, so it is never fetched.
    calls.clear()
    table={'BTCUSDT':46500.5,'ZEROUSDT':0,'NEGUSDT':-1,
           'NANUSDT':float('nan'),'NULLUSDT':None,'ETHUSDT':2500}
    def mixed(s):
        with lock: calls.append(s)
        return table[s]  # BADUSDT raises
    got=ac.prices(['BADUSDT','MES1!',*table],fetch=mixed)
    assert got=={'BADUSDT':None,'MES1!':None,'BTCUSDT':46500.5,
        'ZEROUSDT':None,'NEGUSDT':None,'NANUSDT':None,
        'NULLUSDT':None,'ETHUSDT':2500.0}
    # BADUSDT (raises) and NULLUSDT (None) get one retry each
    # (Epic 4 W4); answered-but-invalid prices do not.
    assert 'MES1!' not in calls and len(calls)==9
    # A dropped first attempt that answers on retry lands.
    attempts={}
    def flaky(s):
        attempts[s]=attempts.get(s,0)+1
        if attempts[s]==1: raise ConnectionResetError('dropped')
        return 42.0
    assert ac.prices(['BTCUSDT'],fetch=flaky)=={'BTCUSDT':42.0}
    # At most max_workers at once, and really parallel.
    active=[0,0]
    def slow(s):
        with lock:
            active[0]+=1;active[1]=max(active)
        time.sleep(0.05)
        with lock: active[0]-=1
        return 1.0
    t=time.monotonic()
    got=ac.prices(syms,fetch=slow,max_workers=5)
    assert time.monotonic()-t<0.75  # serial would be 1.0
    assert set(got.values())=={1.0} and 1<active[1]<=5
    # Deadline: the hung symbol is None, fast ones still land.
    def hung(s):
        if s=='SLOWUSDT': time.sleep(0.5)
        return 2.0
    t=time.monotonic()
    got=ac.prices(['SLOWUSDT','BTCUSDT','ETHUSDT'],fetch=hung,timeout=0.1)
    assert time.monotonic()-t<0.4
    assert got=={'SLOWUSDT':None,'BTCUSDT':2.0,'ETHUSDT':2.0}

def test_tpt_setup_overlay_import():
    # Automatic TPT overlay payload (Tony Dec 20 2026): matching
    # active setups only, terminal excluded, missing home
    # stale-labeled, never silent; no size/P&L crosses. Paint
    # behavior is covered by chart/tests/app_paint.test.ts.
    import json, tempfile
    theme=json.load(open(os.path.join(CORE,'theme.json')))
    assert theme['setup_exit']['hex']=='#7d8797'
    assert theme['setup_live_line']['opacity']==0.65
    # Payload builder: matching active only, terminal excluded,
    # missing home stale-labeled, never silent.
    with tempfile.TemporaryDirectory() as home:
        venue=os.path.join(home,'setups','bitunix')
        os.makedirs(venue)
        base={'symbol':'LTCUSDT','chart_symbol':'LTCUSDT',
              'direction':'long','status':'watching','timeframe':'1d',
              'limit_price':41.0,'target':43.9,'stop':'none',
              'size':26.45,'leverage':50}
        json.dump(dict(base,id='ltc-watch'),
                  open(os.path.join(venue,'a.json'),'w'))
        json.dump(dict(base,id='ltc-old',status='closed_tp'),
                  open(os.path.join(venue,'b.json'),'w'))
        json.dump(dict(base,id='btc-watch',symbol='BTCUSDT',
                       chart_symbol='BTCUSDT'),
                  open(os.path.join(venue,'c.json'),'w'))
        payload=ac.tpt_overlay_payload(
            'LTCUSDT',setups_root=os.path.join(home,'setups'))
        assert [x['id'] for x in payload['setups']]==['ltc-watch']
        assert payload['stale'] is False
        assert 'size' not in payload['setups'][0]['overlay']
    missing=ac.tpt_overlay_payload('LTCUSDT',setups_root='/nope')
    assert missing['stale'] is True and missing['setups']==[]

def test_perf_batches_1_to_4():
    # Dec 20 2026 audit batch 4 (engine part): core trendlines
    # prune keeps identical candidates. Synthetic downtrend on
    # highs is found, broken only by a closed close through it
    # (live bar never breaks). Paint coalescing/precompute are
    # client behavior: perf.test.ts + app_paint.test.ts.
    import math
    rows=[]
    for i in range(40):
        hi=200*math.exp(-0.01*i)
        rows.append({'time':i,'open':hi*0.99,'high':hi,'low':hi*0.98,'close':hi*0.985})
    lines=ac.trendlines(rows,closed=39)
    assert any(l['kind']=='high' and not l['broken'] for l in lines), lines

def test_get_json_gzip_salvage_challenge():
    # Dec 23, 2026 mirror of lib/instrument.py Option A.
    import gzip,http.client,io,urllib.error
    orig_open,orig_sleep=ac.urllib.request.urlopen,ac.time.sleep
    ac.time.sleep=lambda s: None
    try:
        seen=[]
        def fake(req,timeout=None):
            seen.append(req)
            out=outcomes[len(seen)-1]
            if isinstance(out,Exception): raise out
            if isinstance(out,tuple):
                r=io.BytesIO(out[0]);r.headers=out[1];return r
            return io.BytesIO(out)
        ac.urllib.request.urlopen=fake
        outcomes=[(gzip.compress(b'{"ok":true}'),{'Content-Encoding':'gzip'})]
        assert ac._get_json('https://x.test')=={'ok':True}
        assert seen[0].get_header('Accept-encoding')=='gzip'
        seen.clear();outcomes=[http.client.IncompleteRead(b'{"ok":true}')]
        assert ac._get_json('https://x.test')=={'ok':True} and len(seen)==1
        seen.clear()
        outcomes=[urllib.error.HTTPError('https://x.test',403,'Forbidden',{'Server':'cloudflare','Content-Type':'text/html'},io.BytesIO(b'Just a moment')),b'{"ok":true}']
        assert ac._get_json('https://x.test')=={'ok':True} and len(seen)==2
    finally:
        ac.urllib.request.urlopen,ac.time.sleep=orig_open,orig_sleep

def test_trend_1d_blue():
    # Tony Dec 24 2026: computed 1d trends blue, drawings white.
    assert ac.LINE_COLORS['1d']=='rgba(33,150,243,0.9)'

def test_search_favorites_first():
    # Tony Dec 24 2026: "b" is BTCUSDT, although BUSDT is the exact
    # bare-base match. Client ranking mirrors this core order
    # (tickersearch.test.ts).
    import json
    entries=[{'symbol':b+'USDT','base':b,'quote':'USDT','name':n,
              'precision':2,'spot':True,'futures':True}
             for b,n in (('B','BUILDon'),('BTC','Bitcoin'),('BNB','BNB'),
                         ('ETH','Ethereum'),('ETC','Ethereum Classic'),('SOL','Solana'))]
    cat={'entries':entries,'asOf':None,'stale':False,'error':None,'count':len(entries)}
    core=lambda q:[r['symbol'] for r in ac.search_catalog(q,cat=cat)['results']]
    assert core('b')[:2]==['BTCUSDT','BUSDT']
    assert core('et')==['ETHUSDT','ETCUSDT']
    assert core('sol')==['SOLUSDT']
    assert core('')==ac.FAVORITES

def test_rsi_warmup():
    # Fetch walks backward in chunks, oldest first, and stops.
    # RSI math/pane behavior: rsi.test.ts + app_client.test.ts.
    orig=ac.candles;calls=[]
    def fake(symbol,tf,limit,end_time=None,allow_empty=False):
        calls.append((limit,end_time))
        return [{'time':t,'close':float(t)} for t in range(max(1,end_time-limit),end_time)]
    try:
        ac.candles=fake
        assert ac.rsi_warmup('X','1h',[{'time':1000}])==[float(t) for t in range(500,1000)]
        assert calls==[(180,1000),(180,820),(140,640)]
        assert ac.rsi_warmup('X','1h',[{'time':11}])==[float(t) for t in range(1,11)]
    finally: ac.candles=orig

if __name__=='__main__':
    test_theme_objects();test_fvg_after_third();test_open_idx();test_open_levels_equal_open_engulf();test_fixture_invariants();test_favorites_and_dataset();test_watchlist_stub();test_catalog_search_precision();test_live_candle_first_30m();test_live_tick_minimal();test_prices_batched();test_tpt_setup_overlay_import();test_perf_batches_1_to_4();test_get_json_gzip_salvage_challenge();test_trend_1d_blue();test_search_favorites_first();test_rsi_warmup();print('all chart tests pass')
