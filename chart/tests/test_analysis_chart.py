import subprocess,sys,os,re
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
def test_render_invariants(tmp_path=None):
    out='/tmp/chart-test.html'
    subprocess.run([sys.executable,os.path.join(CORE,'analysis_chart.py'),'ETHUSDT','1d','30',out],check=True,capture_output=True)
    h=open(out).read()
    assert "upColor:'#26a69a'" in h and 'rgba(38,166,154,0.7)' not in h
    assert 'fvgCanvas' in h and 'z-index:1' in h and 'z-index:2' in h
    assert 'chartEl.offsetTop' in h
    assert 'timeToCoordinate(o.start)' in h and 'logicalToCoordinate(o.idx)' not in h
    # Midpoint dot must map arithmetic mid price through log scale,
    # not average body pixels (that is the geometric midpoint, drifts on big bodies)
    assert 'priceToCoordinate(dot.mid)' in h and '(yTop+yBot)/2' not in h
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-test.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-test.js'],check=True)
    assert 'rgba(165,214,167,0.15)' in h

def test_fixture_invariants():
    import json
    d=json.load(open(os.path.join(os.path.dirname(__file__),'fixtures/eth-1d4h-20261218.json')))
    rows=d['1d']['data']
    big=[r for r in rows if r['time']=='2026-12-04'][0]
    mid=(big['open']+big['close'])/2
    assert abs(mid-1514.425)<0.01, mid
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'priceToCoordinate(dot.mid)' in src
    assert '(yTop+yBot)/2' not in src
    assert 'logicalToCoordinate(dot.i)' in src
    assert 'timeToCoordinate(o.start)' in src  # opens epoch identity (Dec 21)
    assert src.count("chartEl2.addEventListener('pointerdown'")==1  # >> button guard is separate
    assert src.count("addEventListener('wheel'")==1
    assert 'subscribeVisibleLogicalRangeChange(r=>{{drawMids();' in src  # pinch clamp + redraw
    assert 'sufMin' in src  # live candle excluded from suffix: never undefends midpoint


def test_symbols():
    for sym in ('BTCUSDT','XRPUSDT','LTCUSDT','ETHUSDT'):
        out=f'/tmp/chart-{sym}.html'
        subprocess.run([sys.executable,os.path.join(CORE,'analysis_chart.py'),sym,'1d,4h','60',out],check=True,capture_output=True)
        h=open(out).read()
        assert sym in h and 'toolT' in h and 'ctxRemoveAll' in h
        js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
        open('/tmp/chart-sym.js','w').write(js)
        subprocess.run(['node','--check','/tmp/chart-sym.js'],check=True)

def test_shift_wheel_pan():
    # Shift+wheel pans (downscroll left, upscroll right), zoom unchanged;
    # deltaX fallback because Chromium maps shift+wheel to horizontal delta.
    # Pan free, zoom cap 500.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'e.shiftKey' in src and '(e.deltaY||e.deltaX)>0?-1:1' in src
    assert 'clampRange(r.from+pan,r.to+pan)' in src
    assert 'Math.min(500' in src

def test_deep_zoom_four_candles():
    # Deep zoom (Tony Dec 20 2026: down to 4 candles on screen): every
    # visible-width clamp floors at 4 bars, ceiling stays 500 -- the
    # range-change guard (library pinch/axis scale), aim pinch, wheel,
    # and TF-switch bar-count restore. No 10-bar floor anywhere.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'w>=4&&w<=500' in src
    assert src.count('Math.max(4,Math.min(500')==5  # + >> current-bars width
    assert 'Math.max(10,Math.min(500' not in src
    assert '10..500' not in src

def test_ctrl_wheel_anchored_zoom():
    # Ctrl+wheel zooms anchored on the bar under the cursor: the anchor's
    # fraction of the visible range is preserved, so that bar stays under
    # cursor zoom either direction, cap 500.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'e.ctrlKey' in src
    # True fractional anchor (never the library's ceil index), up to
    # the last future slot so zoom holds while projected (Dec 23).
    assert 'fractionalLogicalAt(e.clientX-rect.left)' in src
    assert 'Math.max(-0.5,Math.min(lastSlot()+0.5,logical))' in src
    assert 'const frac=(anchor-r.from)/w;const from=anchor-frac*nw;' in src
    assert 'clampRange(from,from+nw)' in src

def test_favorites_and_dataset():
    # Core owns Favorites and dataset construction; Space consumes both.
    assert ac.FAVORITES==['BTCUSDT','ETHUSDT','LTCUSDT','XRPUSDT','MES1!']
    ds=ac.dataset('1d',rows)
    assert set(ds)=={'data','fvg','lines','opens','color',
        'computedIndicators','barKey'} and ds['data'] is rows
    assert ds['computedIndicators']==['fvg','opens']  # trends off by default
    h=ac.render('ETHUSDT','1d',rows)
    assert 'tickerSearch' in h and 'MES1!' in h and 'Favorites' in h
    # UI polish (Dec 20 2026): mobile bottom bar never scrolls,
    # controls flex to fit, active state is a green tint.
    assert 'overflow-x:auto' not in h and 'overflow:hidden;background:#0b0e14' in h
    assert 'rgba(0,230,118,.15)' in h and "replace(/USDT$/,'')" in h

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
    tiny=[{'time':'2026-12-01','open':0.000004,'high':0.0000042,'low':0.0000039,'close':0.0000041}]
    h=ac.render('PEPEUSDT','1d',tiny,catalog_entries=entries,precision=10)
    assert 'const PRECISION=10' in h and 'fmtPrice' in h
    assert "priceFormat:{type:'price',precision:PRECISION" in h
    assert 'Search all Bitunix tickers' in h and '1000PEPEUSDT' in h
    assert 'futures only' in h and 'tickerTier' in h
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-catalog.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-catalog.js'],check=True)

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

def test_drawing_menu_trash_only():
    # Drawing menu (click or right-click a drawing) is Make setup +
    # trash (Dec 18 make-setup); the Remove X drawings text shows
    # only on empty-area right-click.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert "ctxRemoveAll').style.display='none'" in src  # click-select
    assert "ctxRemoveAll').style.display=hit>=0?'none':'block'" in src  # contextmenu
    assert "ctxDelete').style.display=hit>=0?'inline-flex':'none'" in src

def test_mobile_tv_gestures():
    # TV gestures (Tony Dec 18): one finger scrolls, long-press gives an
    # inspect cursor that follows the finger, pinch zooms clamped
    # 4..500, touch drawing drag-preview/release-place, TF switch
    # preserves visible bar count with active state, DPR-sharp overlay.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert "addEventListener('pointerdown'" in src and "addEventListener('pointerup'" in src
    assert 'inspecting=true' in src and '}},450);' in src  # long-press timer
    assert 'horzTouchDrag:true' in src and 'pinch:true' in src
    assert 'pinching=true' in src and 'w>=4&&w<=500' in src  # pinch clamp
    assert 'devicePixelRatio' in src and 'setTransform(dpr' in src
    assert 'prevRange.to-prevRange.from' in src  # TF preserve bar count
    assert "classList.toggle('active',b.dataset.tf===t)" in src
    assert 'touch?20:8' in src and 'touch?22:10' in src and 'touch?24:14' in src
    assert "Date.now()-lastTouchAt<1000" in src  # long-press is not menu
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-gesture.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-gesture.js'],check=True)

def test_sticky_cursor():
    # Sticky cursor (Tony Dec 18): long-press place/move, release
    # stays, tap glides, tap on cursor dismisses only.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'let sticky=null,glide=null' in src
    assert 'setSticky({{clientX:cx,clientY:cy}})' in src  # long-press places
    assert 'updateCursor(ev,true);setSticky(ev)' in src  # move (relative ev)
    assert 'if(inspecting&&touch){{inspecting=false;chartBaseline()' in src  # release stays
    assert 'Math.hypot(a.x-sx,a.y-sy)<28' in src and 'dismissSticky()' in src
    assert 'else glideTo(e)' in src and 'requestAnimationFrame(glideStep)' in src
    assert 'sticky.idx=best' in src  # TF remap by time
    assert 'glideDrag=true' in src and 'glideFrom.sx+(e.clientX-glideFrom.x)' in src  # relative glide anywhere
    # Relative glide only (Tony Dec 18, jump on continue): with a
    # sticky cursor up, long-press never re-places at the finger;
    # anchor price is unsnapped so release does not jump to the
    # snapped level; logical is the bar slot (Dec 23 horizontal snap).
    assert 'if(!sticky&&!exitPick)lpTimer=setTimeout' in src  # no inspect while picking exit ray
    assert src.count('idx:a.idx,logical:a.idx,time:a.time')==2  # setSticky + glide target
    assert 'price:candles.coordinateToPrice(a.y)??a.price' in src
    assert 'logicalToCoordinate(sticky.logical??sticky.idx)' in src
    assert 'sticky.logical=best' in src  # TF remap
    # Resume exact (Tony Dec 18, still jumping): glide origin resets
    # at the 10px threshold crossing, so the first delta is zero and
    # the cursor resumes from exactly where it was left instead of
    # teleporting by the threshold distance on activation.
    assert 'if(glideFrom){{glideFrom.x=e.clientX;glideFrom.y=e.clientY;}}' in src
    # Library crosshair guard (Tony Dec 18, still not working; Claude
    # root cause): lightweight-charts fires subscribeCrosshairMove for
    # touch too, overwriting the touch-owned cursor with the finger's
    # absolute point during inspect/glide and right after release.
    # The handler is mouse-only: it returns while a touch is active
    # and for 800ms after the last touch.
    assert 'subscribeCrosshairMove(p=>{{if(drawAim)return;if(touchActive||Date.now()-lastTouchAt<800)return;' in src  # aim hover no-op Dec 20

def test_static_drawings_localstorage():
    # Static chart save drawings (Tony Dec 18): per-symbol
    # localStorage, guarded load (corrupt/blocked storage never
    # breaks the chart), save on every drawMids so create/drag/
    # delete/clear all persist, anchors remap idx by time on
    # load and TF switch (bar window shifts between sessions).
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert "localStorage.getItem('drawings:'+'{symbol}')" in src
    assert "localStorage.setItem('drawings:'+'{symbol}',dj)" in src  # dirty-checked save
    assert 'Array.isArray(saved)' in src and '}}catch(_){{}}' in src
    assert 'function paintMids(){{syncAimBar();remapDrawings();saveDrawings();' in src  # coalesced paint still saves
    assert 'function remapDrawings()' in src and 'an.idx=idxForTime(an.time)' in src
    assert 'data=d.data;precomputeDataset();remapDrawings();' in src  # TF switch
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    assert "localStorage.getItem('drawings:'+'ETHUSDT')" in h
    assert "localStorage.setItem('drawings:'+'ETHUSDT'" in h
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-drawings.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-drawings.js'],check=True)


def test_make_setup():
    # Make setup (Tony Dec 18): right-click/tap a drawing offers
    # Make setup beside trash; form collects direction, trigger,
    # timeframe, TP, size, category (direction/category never
    # defaulted silently) and copies a spec with anchor
    # nomenclature for Trade Assistant confirmation. It never
    # creates a trade or setup itself.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    # Icon only beside trash (Tony Dec 18: text not the best):
    # crosshair/target glyph, name kept in title/aria-label.
    assert 'id="ctxMakeSetup" title="Make setup" aria-label="Make setup"><svg' in src
    assert '>Make setup</button>' not in src
    assert "ctxMakeSetup').style.display=hit>=0?'inline-flex':'none'" in src
    # Sticky footer (Tony Dec 18): Save/Cancel/Copy always
    # visible, footer padding clears the Muse bottom taskbar.
    assert 'id="suFooter" style="position:sticky;bottom:0' in src
    assert '>Save</button>' in src and 'Save setup</button>' not in src
    assert '>Copy</button>' in src and 'Copy setup spec</button>' not in src
    for fid in ('suDirection','suTrigger','suTf','suTp','suSize','suCategory','suCopy'):
        assert f'id="{fid}"' in src
    # Segmented one-tap pickers (Tony Dec 18): Long/Short side by
    # side, same for trigger, trigger timeframe, category; no
    # dropdowns left except the dynamic exit-line list.
    # Direction/category still start unpicked (hidden input
    # value ''), Long paints green, Short red.
    for fid in ('suDirection','suTrigger','suTf','suCategory'):
        assert f'data-seg="{fid}"' in src, fid
        assert f'<select id="{fid}"' not in src, fid
        assert f'<input type="hidden" id="{fid}">' in src, fid
    assert 'data-val="long" data-on="#00e676"' in src
    assert 'data-val="short" data-on="#ff5252"' in src
    for tf in ('30m','1h','4h','1d','1w'):
        assert f'data-seg="suTf" data-val="{tf}"' in src, tf
    assert 'function paintSegs()' in src and "aria-pressed" in src
    assert '<select id="suExitLine"' not in src  # pick on chart, no dropdown
    assert '<input type="hidden" id="suExitLine">' in src
    # Exit trigger radios (Tony Dec 18): clean radio list instead
    # of wrapping segmented buttons; same values feed #suExit.
    assert 'data-seg="suExit"' not in src
    assert '<input type="hidden" id="suExit">' in src
    assert 'role="radiogroup" aria-label="Exit trigger"' in src
    for v in ('none','existing','draw_t','draw_h','price'):
        assert f'name="suExitRadio" value="{v}"' in src, v
    assert 'accent-color:#2962ff' in src
    assert '>Existing ray</label>' in src and 'Existing line' not in src
    # Expiry chips capitalized labels (Tony Dec 18), values stay
    # lowercase max_wait durations.
    for lab in ('2 Days','1 Week','2 Weeks','1 Month','2 Months'):
        assert f'>{lab}</button>' in src, lab
    # OHLC readout (Tony Dec 18): no M midpoint value up top.
    assert "' M'+v(" not in src
    assert "' C'+v(fmtPrice(r.close))+' '+v(sign" in src  # fmtPrice: tiny prices (Dec 20 catalog)
    # No status picker at all (Tony Dec 18): system derives
    # Watching/Live from the entry price (blank = watching/not in
    # position, filled = live/in position).
    assert 'suStatus' not in src
    assert "const status=entry!==''?'live':'watching';" in src
    assert 'Filled = live, in position. Blank = watching, not in position yet.' in src
    # Instrument polymorphic (Tony Dec 18): Spot/Futures buttons;
    # Spot quantity only, Futures margin + leverage, unpicked
    # shows neither and blocks save/copy.
    assert 'data-seg="suInstrument" data-val="spot"' in src
    assert 'data-seg="suInstrument" data-val="futures"' in src
    for fid in ('suSizeWrap','suFutWrap','suMargin','suLeverage'):
        assert f'id="{fid}"' in src, fid
    assert "err('Pick Spot or Futures.')" in src
    assert "err('Quantity must be a number above 0.')" in src
    assert "err('Margin must be a number above 0.')" in src
    assert "err('Leverage must be a number above 0.')" in src
    assert "size:inst==='spot'?Number(size):null" in src
    assert "margin:inst==='futures'?Number(margin):null" in src
    assert "'Margin: '+su.margin+' USDT, leverage '" in src
    assert "existing.instrument||'spot'" in src  # legacy = spot qty
    # Trigger names (Tony Dec 18): Close trigger vs Limit, one
    # word each; internal values stay close/line_limit.
    assert '>Close</button>' in src and '>Limit</button>' in src  # buttons exactly Close/Limit
    assert 'Candle close through line' not in src
    assert "'Close trigger, '+su.tf+' close '" in src
    assert "'Limit, resting inside the '" in src
    # Expiry (Tony Dec 18): quick chips + calendar picker in the
    # pane; backend max_wait is a duration from created, so the
    # calendar converts a picked date to a whole-day duration and
    # the spec carries max_wait, not a bare date. Default chip =
    # timeframe default (1w 60d, 1d 14d, intraday 2d).
    for fid in ('suMaxWait','suExpiry','suExpiryHint'):
        assert f'id="{fid}"' in src, fid
    for v in ('2 days','1 week','2 weeks','1 month','2 months'):
        assert f'data-seg="suMaxWait" data-val="{v}"' in src, v
    assert 'type="datetime-local"' in src
    assert 'function maxWaitDays(mw,tf)' in src
    assert "tf==='1w'?60:tf==='1d'?14:2" in src
    assert 'fmtMaxWaitMs(waitMs)' in src  # calendar keeps hour/minute
    assert "'Max wait: '" in src and 'from created, expires ' in src
    assert 'maxWait:v(' in src and 'createdAt:' in src
    assert "(expired?'Expired ':'Wait ')" in src and "parts.push('exp '+" in src  # badge parts join with ·
    assert 'EXPIRED' not in src and 'WATCHING' not in src
    assert 'setupPaneDrag' not in src  # pane static, not draggable
    # No trigger preselect; timeframe defaults 1d only (Tony).
    assert "suTrigger').value=existing?existing.trigger:''" in src
    assert "suTf').value=existing?existing.tf:'1d'" in src
    assert "err('Pick Close or Limit.')" in src
    assert 'function anchorLabel(d)' in src and 'function buildSetupSpec()' in src
    assert 'Make setup (confirm before creating):' in src
    assert 'nothing created yet' in src
    # TPT_HOME cutover (Dec 20 2026, TPT ADR-0025): the copied spec
    # names the create CLI invocation and where the file lands.
    assert 'Create via execution/create_setup.py with TPT_HOME set' in src
    assert '$TPT_HOME/setups/<venue>/' in src
    # Fresh form for a new setup; reopening a saved setup edits its
    # saved values (not a silent default).
    assert "suDirection').value=existing?existing.direction:''" in src
    assert "suCategory').value=existing?existing.category:''" in src
    assert 'Number(an.price.toPrecision(8))' in src  # no raw-float anchors
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    assert 'BITUNIX:ETHUSDT (Bitunix spot)' in h
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-setup.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-setup.js'],check=True)


def test_setup_overlay():
    # Setup overlay (Tony Dec 18): watching badge + white ray, live entry
    # ray green/red with fill marker and muted setup line, TP/SL
    # dotted, Positions toggle, P&L/qty hidden by default, exit
    # pick existing/draw/price/none in Make setup, reanchor updates
    # setup (overlay geometry derives from the drawing). No auto
    # trade: saving is chart-local only.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    for fid in ('positionsToggle','pnlToggle','suSl','suEntry',
                'suExit','suExitLine','suExitPrice','suSave'):
        assert f'id="{fid}"' in src, fid
    assert 'id="pnlToggle">' in src  # unchecked: hidden by default
    assert 'positionsOn=true,pnlOn=false' in src
    # No LIVE badge since Dec 20 2026: entry ray color means live.
    # Waiting look (Dec 22 2026 final, Space parity): thin
    # white ray like a normal horizontal ray (single 1.5px
    # stroke, no outline/shading/glow; 3px read too thick)
    # from the anchor right only, Wait C+/C- badge filled and
    # outlined green for longs / red for shorts, expired
    # gray with no waiting stroke, no yellow, no long/short.
    assert "'Wait '" in src and 'WATCHING' not in src and '● LIVE' not in src
    assert '#ffd54f' not in src
    assert "if(!live&&!expired){{ctx.strokeStyle='#ffffff';" in src
    assert 'ctx.lineWidth=3' not in src and 'lineWidth=6' not in src
    # Pill right edge sticks left of the anchor, clamped /
    # pressed toward price (setupBadge bx clamp).
    assert 'const bx=Math.max(4,Math.min(x-w,OW-(window.__axisW||65)-w-2))' in src
    assert "pts[0],pts[1],expired?'#b0bec5':dirColor,expired?'#b0bec5':dirColor" in src
    assert "expired?'#b0bec5':dirColor" in src  # badge fill: gray/direction
    assert "su.direction==='long'?'C+':'C-'" in src
    # Local live entry anchors at fill time, else the drawing
    # anchor (startX=pts[0]); no invented fill point.
    assert "const fillIdx=su.entryTime?nearestIdx(su.entryTime):null" in src
    assert 'ctx.moveTo(startX,ey);ctx.lineTo(rx,ey)' in src
    assert "su.direction==='long'?'#00e676':'#ff5252'" in src  # entry ray color
    # No ENTRY word since Dec 20 2026: blue axis price label only.
    assert "'ENTRY '+" not in src and 'rgba(209,212,220,0.35)' in src  # muted live line
    assert 'ctx.setLineDash(live?[9,6]:[2,4])' in src  # live TP/SL longer dash
    assert 'if(pnlOn){{parts.push(' in src  # qty/pnl only behind toggle
    assert "localStorage.getItem('setups:'+'{symbol}')" in src
    assert 'pendingExitSetupId' not in src  # draw exit happens in-pane pick flow now
    assert 'function linePoints(d,factor)' in src  # reanchor derives geometry
    assert 'never\n// places a trade' in src or 'never places a trade' in src.replace('// ','')
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-overlay.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-overlay.js'],check=True)

def test_tpt_setup_overlay_import():
    # Automatic TPT overlay (Tony Dec 20 2026): active setup
    # files paint entry/TP/SL/exit without a hand-saved chart
    # copy. Watching white ray+badge vs live solid ray, stale labeled
    # on-chart, no P&L/qty in the imported shape.
    import json, tempfile
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'function drawTptSetups(ctx)' in src
    assert 'drawTptSetups(ctx);' in src
    assert 'STALE TPT setups unavailable' in src
    assert 'tpt_overlay=tpt_overlay_payload(symbol)' in src
    # Imported badge never carries pnl/qty parts.
    imported=src.split('function drawTptSetups')[1].split('function drawSetups')[0]
    assert 'pnlOn' not in imported and 'parts.push' not in imported
    # Exit/live ray contrast (Tony Dec 20 2026: yellow ray barely
    # visible, then longer dashes still muddy over the duplicate
    # computed/hand line): theme setup_exit gunmetal #7d8797
    # (Tony Dec 21 2026 pick over gold/silver), solid
    # 2.5px with no dark casing/halo, no exit dashes, badge matches;
    # live setup line 0.65 alpha. Countdown into the price
    # axis (TradingView style, Space-first, core port): the
    # chip is gone; current price over countdown paints as a
    # 34px DOM box in the axis stack, library last-value
    # label off, axis minimumWidth 78 on every TF (axis
    # tightening Dec 20-21 2026: hyphen tick removed; Dec 21
    # library geometry, box on the even-floored axis boundary,
    # text at axis+10, width hugs the longer line, weekly
    # countdown shrinks a font step to fit).
    # Exit badge at the line's initial anchor (Dec 21 2026),
    # centered on it; anchor out of view clamps to the visible
    # edge with y following the line at the clamped center.
    import json as _json
    theme=_json.load(open(os.path.join(CORE,'theme.json')))
    assert theme['setup_exit']['hex']=='#7d8797'
    assert theme['setup_live_line']['opacity']==0.65
    assert src.count("THEME['setup_exit']['hex']")>=6
    # Badge background is the same gunmetal, text stays dark.
    assert "ctx.fillStyle='#05070a';ctx.fillText(text,bx+7,by+13)" in src
    assert 'rgba(5,7,10,0.85)' not in src  # no casing/halo underlay
    assert 'rgba(255,183,77,0.9)' not in src  # old thin exit stroke gone
    assert 'setLineDash([10,4])' not in src  # exit dashes gone, solid
    assert 'id="lastPriceLabel"' in src
    assert 'id="lastPriceText"' in src
    assert 'id="candleCountdown"' in src
    assert 'function candleCountdownText()' in src
    assert 'setInterval(paintCandleCountdown,500)' in src
    assert 'minimumWidth:78' in src
    assert 'class="tick"' not in src  # hyphen bar gone
    assert 'padding-left:10px' in src
    assert 'widest()+16>axisW' in src
    assert 'chartW-(chartW%2)-axisW' in src
    assert 'axisX+10' in src
    assert 'function exitBadge(ctx,text,pts,color)' in src
    assert 'pts[0]-w/2' in src  # centered on initial anchor
    assert 'const cx=bx+w/2' in src  # clamped: y follows line
    assert src.count("exitBadge(ctx,'Exit")==4
    assert 'lastValueVisible:false' in src
    assert 'height:34' in src and 'dom:true' in src
    assert 'subtext:candleCountdownText()' in src
    assert "key:'last'" not in src  # no library last-price obstacle
    assert 'close </span>' not in src  # chip wording gone
    assert "live?'rgba(209,212,220,0.65)'" in src
    # Waiting entry-line form: thin white ray (single 1.5px
    # stroke), anchor-start right only; price-only form same
    # white ray from the matching local ray anchor. Wait
    # badge direction-filled+outlined, never yellow.
    assert 'ctx.lineWidth=live?2:1.5' in src and 'lineWidth=6' not in src
    assert 'ctx.lineWidth=3' not in src
    assert "ctx.strokeStyle=live?'rgba(209,212,220,0.65)':'#ffffff'" in src
    assert "badgeX,badgeY===null?24:(entryPts?entryPts[1]:badgeY),dirColor,dirColor" in src
    assert '#ffd54f' not in src and 'WATCHING' not in src
    assert "ov.status==='trigger_retry'?'Retry ':'Wait '" in src
    assert "ov.direction==='long'?'C+':'C-'" in src
    # Live entry/TP/SL anchoring: fill time when carried, else
    # entry-line initial anchor, else matching local ray anchor;
    # live entry price draws even with an entry line, from
    # startX, never the pane's left edge by default.
    assert 'ov.entryPrice&&(live||!entryPts)' in src
    assert 'const fillX=live&&ov.entryTime?xAtLogical(epochToLogical(ov.entryTime)):null' in src
    assert 'const ax=fillX!==null?fillX:(entryPts?entryPts[0]:(anchorRay?xAtLogical(anchorRay.a.idx):null))' in src
    assert 'tptHLine(ctx,ov.entryPrice,startX,dirColor,2,[])' in src
    assert 'tptHLine(ctx,price,startX,color,1.5' in src
    ov={'setups':[{'id':'ltc-1','overlay':{
        'state':'watching','status':'watching','direction':'long',
        'timeframe':'1d','entryKind':'line_limit','entryPrice':41.84,
        'entryLine':[{'time':1764892800,'price':31.16},
                     {'time':1766016000,'price':40.12}],
        'bufferPct':0.3,'tp':43.9,'sl':None,'exitPrice':None,
        'exitLine':[{'time':1759536000,'price':72.28},
                    {'time':1765843200,'price':42.93}],
        'exitTimeframe':'1d'}}],
        'stale':True,'label':'STALE mirrored 8:01 PM'}
    h=ac.render('LTCUSDT','1d',rows,tpt_overlay=ov)
    assert 'STALE mirrored 8:01 PM' in h and 'ltc-1' in h
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-tpt-overlay.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-tpt-overlay.js'],check=True)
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

def test_exit_pick_on_chart():
    # Pick exit ray on chart (Tony Dec 18 2026): Existing ray /
    # Draw trend ray / Draw horizontal ray collapse the setup pane
    # to a small horizontal context bar (X cancel, check appears
    # once a ray is tapped or drawn and confirms either kind),
    # bar/tools/OHLC + indicators hide so the limited UI reads
    # purposeful, rays highlight amber, draw arms its tool, pane
    # returns with state; cancel restores the prior exit and
    # discards an unconfirmed drawn ray.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    for fid in ('exitPickBar','exitPickLabel','exitPickCancel','exitPickConfirm'):
        assert f'id="{fid}"' in src, fid
    assert 'aria-label="Cancel exit pick"' in src
    assert 'aria-label="Confirm exit ray"' in src
    assert 'body.pickExit #bar,body.pickExit #tools,body.pickExit #ohlc{{display:none}}' in src
    assert "document.body.classList.add('pickExit')" in src
    assert "document.body.classList.remove('pickExit')" in src
    assert 'function startExitPick(kind)' in src
    assert "startDrawAim(kind==='draw_t'?'t':'h')" in src  # center aim auto-armed Dec 20
    assert 'function cancelExitPick()' in src and 'function confirmExitPick()' in src
    assert "document.getElementById('exitPickConfirm').style.display=cand?'inline-flex':'none'" in src
    assert 'exitPick.candidateId=nd.id' in src  # drawn ray becomes candidate
    assert "drawings[hit].id!==exitPick.setupId" in src  # setup ray not pickable
    assert 'pick.priorExit' in src and 'pick.priorLine' in src  # cancel restores
    assert 'if(!exitPick)for(const b of fvgBoxes)' in src  # indicators hide
    assert 'if(!exitPick)drawSetups(ctx)' in src
    assert "rgba(255,183,77,0.85)" in src  # eligible rays highlight amber
    assert "startExitPick(r.value)" in src  # radio enters pick; re-tap re-picks
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-exitpick.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-exitpick.js'],check=True)


def test_pane_clip_and_margins():
    # Tony Dec 19 2026: midpoint dots (and drawings/trends) crossed
    # into the price axis when scrolling left, because the overlay
    # canvas spans the axes and only FVG was clipped; anchors past
    # the pane edge still get coordinates, so unclipped content
    # paints over the axis. drawMids now clips the overlay ctx to
    # the pane (PW x PH, time-axis footer excluded), axis labels
    # restore/unclip around themselves, FVG clipPath gains the
    # bottom inset, badges clamp to pane height, bar label clamps
    # inside pane width. Tighter default vertical margins same
    # turn: scaleMargins 5%/5% (library default 20%/10%) for
    # taller candles, wicks still clear of header/footer.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'scaleMargins:{{top:0.05,bottom:0.05}}' in src
    assert "fvgCanvas.style.clipPath='inset(0 '+axisW+'px '+timeH+'px 0)'" in src
    assert 'PW=Math.max(0,OW-axisW);PH=Math.max(0,OH-timeH)' in src
    assert 'const clipPane=()=>{{ctx.save();ctx.beginPath();ctx.rect(0,0,PW,PH);ctx.clip();}};' in src
    assert src.count('clipPane();')>=3  # initial + date pill + paintAxisLabels re-clip (Dec 20 labels)
    assert 'if(!on||exitPick){{ctx.restore();return;}}' in src
    assert 'const lx=Math.max(0,Math.min(x-w/2,PW-w));' in src
    assert 'let by=Math.max(2,Math.min(y-9,(PH||OH)-20));' in src
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-paneclip.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-paneclip.js'],check=True)


def test_perf_batches_1_to_4():
    # Dec 20 2026 audit batches: (1) price-axis watch rAF loop,
    # (2) paints coalesced to one per frame, (3) precompute
    # (midpoint dots suffix scan, epochs, spacing, id maps),
    # (4) dataset cache is Space-side (wrapper), core trendlines
    # prune keeps identical candidates (checked live vs the old
    # algorithm on 20 symbol/TF datasets when landed).
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    assert 'function paintMids()' in src and 'paintRaf=requestAnimationFrame' in src
    assert 'startAxisWatch(e.pointerId)' in src and 'axisSentinel' in src
    assert 'precomputeDataset()' in src and 'sufMin' in src and 'for(const dot of midDots)' in src
    assert 'j<data.length-1' not in src  # O(n^2) defended scan gone
    assert 'savedDrawingsJson' in src  # localStorage write only when dirty
    # Trendlines: synthetic downtrend on highs is found, broken
    # only by a closed close through it (live bar never breaks).
    import math
    rows=[]
    for i in range(40):
        hi=200*math.exp(-0.01*i)
        rows.append({'time':i,'open':hi*0.99,'high':hi,'low':hi*0.98,'close':hi*0.985})
    lines=ac.trendlines(rows,closed=39)
    assert any(l['kind']=='high' and not l['broken'] for l in lines), lines

def test_no_loading_text_fade_only_pinned():
    src=open(os.path.join(CORE,"analysis_chart.py")).read()
    # No loading text (Tony Dec 21 2026): fade sufficient
    # and clean; switch/cold show no Loading text/banner/
    # overlay, error/stale/upstream notices remain in the
    # Space port (perf.ts chartErrorSurface + App banner).
    assert "No loading text" in src
    assert "TRANSITION_LOADING_DELAY_MS" not in src
    assert "Loading chart" not in src
    # Switch fade (Tony Dec 21 2026, instant switch felt
    # jarring): dim + ease back, data never delayed,
    # reduced motion skips it. Tuned same day (BTC->LTC
    # cached felt instant): dim held 150ms via transition
    # delay, then 260ms fade-in; data paint never held.
    assert "SWITCH_FADE_DIM_OPACITY=0.4,SWITCH_FADE_HOLD_MS=150,SWITCH_FADE_IN_MS=260" in src
    assert "SWITCH_FADE_HOLD_MS+'ms'" in src
    assert "function switchFadeIn()" in src
    assert "if(t!==curTf)switchFadeIn();" in src
    assert "prefers-reduced-motion: reduce" in src

def test_to_current_and_reset_view():
    # Tony Dec 21 2026: >> bottom-right 15+ bars back in
    # history (Dec 23, never in the future) brings current bars preserving zoom; right-click pane
    # Reset View = current bars + default count (mobile 60,
    # desktop 180, latest + 2 right offset). Tap-select menu
    # never shows Reset View (right-click only).
    src=open(os.path.join(CORE,"analysis_chart.py")).read()
    for needle in [
        'id="toCurrentBtn"',
        "aria-label=\"Go to current bars\"",
        '#toCurrentBtn{{display:none;position:absolute;right:86px;bottom:34px;z-index:8;margin:0;width:44px;height:32px;padding:0;border:1px solid #363a45;border-radius:999px;background:rgba(30,34,45,.95)',
        'M6 5l7 7-7 7M13 5l7 7-7 7',
        "const CURRENT_RIGHT_OFFSET_BARS=2,RETURN_BUTTON_AFTER_BARS=15;",
        "Math.min(data.length,MOBILE?60:180)",
        "range.to<=data.length+CURRENT_RIGHT_OFFSET_BARS-RETURN_BUTTON_AFTER_BARS",
        "function goToCurrentBars()",
        "function resetView()",
        'id="ctxResetView">Reset View</button>',
        "document.getElementById('ctxResetView').onclick=resetView;",
        "document.getElementById('ctxResetView').style.display='block';",
        "document.getElementById('ctxResetView').style.display='none';",
        "subscribeVisibleLogicalRangeChange(updateToCurrentBtn)",
        "function initialRange(){{chart.timeScale().setVisibleLogicalRange(resetViewRange());",
    ]:
        assert needle in src, needle
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-tocurrent.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-tocurrent.js'],check=True)

def test_labels_center_drawing_undo():
    # Tony Dec 20 2026, Space-first then synced into core:
    # (1) axis labels stack, horizontal-ray white/black + entry
    # blue/white + TP green / SL bearish-red black-text library
    # price lines, no ENTRY word/fill dot, no LIVE badge,
    # Exit C-/C+; (2) drawing: mobile center-seeded, desktop
    # cursor-is-anchor (Tony Dec 21: hover absolute, click
    # places, hold+move drags, release confirms, Escape
    # cancels, no desktop center seed), blue placement
    # cursor, solid blue anchor dot r3, selected ray stays
    # white; (3) drawing edit polish: ray-body drag, Delete
    # key, undo/redo for create/delete/clear/move.
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    for needle in [
        'function stackAxisLabels','function planLibraryLabels',
        'function paintAxisLabels','candles.createPriceLine',
        "key:'ray:'+d.id,price:d.a.price,y:y,bg:'#ffffff',fg:'#000000'",
        "key:'entry:'+su.id,price:su.entryPrice,y:ey,bg:'#2962ff',fg:'#ffffff'",
        "labelBg] of [[su.tp,'TP','#00e676','#00e676'],[su.sl,'SL','#ff5252'",
        "ctx.setLineDash(live?[9,6]:[2,4])",
        "'Exit '+(su.direction==='long'?'C-':'C+')",
        'function startDrawAim','function seedAimCursor',
        'function confirmAimAnchor','function drawDown(e)',
        "drawAim.cursor=aimSnapAt(Math.max(0,OW-axisW)/2",
        'function aimCursorAtEvent(e)',
        "if(!MOBILE){{drawAim.cursor=null;return;}}",
        "drawG={{k:'desktop',id:e.pointerId}}",
        "drawAim.cursor=aimCursorAtEvent(e)",
        "e.key==='Escape'&&drawAim",
        # Drawing chip (Dec 22 2026): tiny bottom-left
        # status+X, no instruction text, only X touches,
        # fades while dragging/pinching.
        "'Horizontal':(drawAim.stage===2?'Trend 2/2':'Trend 1/2')",
        "bar.style.opacity=aiming?'0':'1'",
        "#aimBar{{display:none;position:fixed;left:max(12px",
        "pointer-events:none;transition:opacity .15s",
        "#aimBar button{{margin:0;width:44px;height:44px;pointer-events:auto;",
        "ctx.arc(ax,ay,3,0,7)",
        "ctx.fillStyle=isCand?'#ffb74d':'#2962ff'",
        # One click lights only the selected drawing's anchors:
        # selection/candidate paint by index, never id equality
        # (duplicate ids lit every anchor, Tony Dec 21 2026).
        "if(isCand||(di===selected&&!exitPick&&!drawAim))",
        "candidateIdx=(hit>=0&&drawings[hit].id!==exitPick.setupId)?hit:-1;",
        "const isCand=di===candIdx;",
        'function armRayDrag','function applyRayDrag',
        # Drags instance-exact by index (audit Dec 21 2026):
        # body/anchor drag never resolves to an id twin.
        'rayDrag={{id:d.id,idx:selected',
        'dragBefore={{drawingId:d.id,idx:selected',
        'function undoDrawings','function redoDrawings',
        # One press = one snapshot (Dec 21 remove-all bug):
        # held-key repeats never pop another snapshot.
        'if(!e.repeat){{if(e.shiftKey)redoDrawings();else undoDrawings();}}',
        'if(!e.repeat)redoDrawings();',
        'applyUndoSnapshot(undoStack.pop())',
        'applyUndoSnapshot(redoStack.pop())',
        'function deleteSelectedDrawing','function removeAllDrawings',
        "e.key==='Delete'||e.key==='Backspace'",
        'id="toolUndo"','id="toolRedo"','id="aimBar"',
    ]:
        assert needle in src, needle
    for gone in ['drawMode','pendingAnchor',"'ENTRY '+","'● LIVE '",
                 "'EXIT '+(su.direction","Ray · tap confirms","Ray · click places"]:
        assert gone not in src, gone
    # Desktop release confirms in drawUp, never drawMove
    # (a misplaced block there is unreachable: !MOBILE returns
    # first, so click+hold+move would never confirm).
    move=src.split('function drawMove(e)')[1].split('function drawUp(e)')[0]
    up=src.split('function drawUp(e)')[1].split('// Drawing edit polish')[0]
    assert "drawG.k==='desktop'" in up and 'confirmAimAnchor()' in up
    assert 'confirmAimAnchor()' not in move
    # Undo/redo dispatch is repeat-guarded in both key
    # branches; a bare dispatch would reintroduce the
    # hold-to-clear-the-stack bug.
    assert src.count('if(!e.repeat)') == 2
    assert 'e.preventDefault();if(e.shiftKey)redoDrawings()' not in src
    assert 'e.preventDefault();redoDrawings();' not in src
    # LIFO identity/order (Dec 21 two-ray bug): core records
    # the pre-create snapshot at draw time, before the new
    # ray lands, so two rays stack [before A, before B] and
    # undo pops before-B (removes newest B, keeps A); redo
    # pops the snapshot undo pushed (both rays). Unique
    # random ids keep ray identity distinct same-ms.
    confirm=src.split('function confirmAimAnchor()')[1].split('let aimPinch')[0]
    assert confirm.index('if(!exitPick)pushUndo();') < confirm.index('drawings.push(nd);')
    assert confirm.count("Math.random().toString(36).slice(2,8)") == 2
    h=ac.render('ETHUSDT','1d',rows,{'1d':rows,'4h':rows})
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    open('/tmp/chart-labels.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-labels.js'],check=True)

def test_tp_sl_percent_label_pinned():
    # Tony Dec 21 2026: TP/SL left label while moved reads
    # "TP +2.9% H" (percent from entry, one decimal max,
    # snap letter only when snapped). Core render() is the
    # canonical helper; Space pick.ts ports it. Core has no
    # TP/SL pick yet, so core paints the percent beside the
    # form fields; entry ref = fill, else entry line at the
    # latest bar with the line-limit buffer.
    src=open(os.path.join(CORE,"analysis_chart.py")).read()
    for needle in [
        "function fmtPctFromEntry(price,entryRef,direction)",
        "function tpSlPickLabel(field,price,entryRef,direction,snapLabel,chosen)",
        "one decimal",
        "max (+3% not +3.0%, zero unsigned)",
        "if(/^[OHLCM]$/.test(snapLabel||''))parts.push(snapLabel);",
        "function setupEntryRef()",
        "function syncTpSlPct()",
        'id="suTpPct"',
        'id="suSlPct"',
    ]:
        assert needle in src, needle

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

def _run_slot_js(tf,data,checks):
    # Execute the real rendered helpers in node against a fake time
    # scale with the library's own semantics: coordinateToLogical is
    # ceil(), logicalToCoordinate is 0 for a non-integer.
    h=ac.render('ETHUSDT',tf,data)
    js=re.findall(r'<script>(.*?)</script>',h,re.S)[-1]
    def cut(start,end):
        i=js.index(start);return js[i:js.index(end,i)]
    import json
    prog='\n'.join([
        "const assert=require('assert');const curTf="+json.dumps(tf)+";",
        'const data='+json.dumps(data)+';',
        "const SP=10,X0=5,chart={timeScale:()=>({",
        "coordinateToLogical:x=>Math.ceil((x-X0)/SP),",
        "logicalToCoordinate:l=>Number.isInteger(l)?X0+l*SP:0})};",
        cut('const TF_SECS=','function candleCountdownText'),
        'let dataEpochs=[];',
        cut('function precomputeDataset','// Lazy midpoints'),
        'precomputeDataset();',
        cut('function nearestIdx','// Bar slots'),
        cut('const FUTURE_BARS=','const chart='),
        cut('const CURRENT_RIGHT_OFFSET_BARS=','function defaultVisibleBars'),
        cut('function isScrolledBack','function currentBarsRange'),
        cut('function xAtLogical','// True fractional'),
        cut('function fractionalLogicalAt','function tptLinePoints'),
        checks])
    subprocess.run(['node','-e',prog],check=True)

def test_future_slots_and_horizontal_snap():
    # Tony Dec 23 2026 (ADR future-projection): 500 dated future
    # slots; every cursor stands on a slot center.
    _run_slot_js('1d',rows,"""
    assert.strictEqual(FUTURE_BARS,500);
    const t=futureBarTimes();
    assert.strictEqual(t.length,500);
    assert.deepStrictEqual(t.slice(0,2),['2026-12-04','2026-12-05']);
    assert.ok(t.every((x,i)=>!i||x>t[i-1]));
    // Unbiased: the slot flips at bar midpoints, not at ceil().
    assert.strictEqual(fractionalLogicalAt(X0+1.4*SP).toFixed(6),'1.400000');
    assert.strictEqual(snapBarIdx(fractionalLogicalAt(X0+1.4*SP)),1);
    assert.strictEqual(snapBarIdx(fractionalLogicalAt(X0+1.6*SP)),2);
    assert.strictEqual(xAtLogical(snapBarIdx(7.3)),X0+7*SP);
    assert.strictEqual(snapBarIdx(-9),0);
    assert.strictEqual(snapBarIdx(1e9),502);
    // Future times round-trip and never clamp to the live bar.
    const live=Date.parse('2026-12-03')/1000;
    assert.strictEqual(epochAtBarIdx(2),live);
    assert.strictEqual(epochAtBarIdx(12),live+10*86400);
    assert.strictEqual(idxForTime(live+10*86400),12);
    assert.strictEqual(idxForTime(live+9999*86400),502);
    assert.strictEqual(idxForTime(live-86400),1);
    """)
    intraday=[dict(r,time=1766000000//14400*14400+i*14400) for i,r in enumerate(rows)]
    _run_slot_js('4h',intraday,"""
    const t=futureBarTimes();
    assert.strictEqual(t[0],data[2].time+14400);
    assert.strictEqual(t[499],data[2].time+500*14400);
    assert.strictEqual(idxForTime(t[499]),502);
    """)

def test_return_button_history_only():
    # Tony Dec 23 2026: >> appears at 15 bars back, never future.
    _run_slot_js('1d',[dict(rows[0],time=f'2026-{m:02d}-{d:02d}') for m in (9,10) for d in range(1,29)],"""
    const now=data.length+CURRENT_RIGHT_OFFSET_BARS,at=to=>isScrolledBack({from:to-40,to:to});
    assert.strictEqual(at(now),false);
    assert.strictEqual(at(now-14.9),false);
    assert.strictEqual(at(now-15),true);
    assert.strictEqual(at(now+1),false);
    assert.strictEqual(at(now+400),false);
    assert.strictEqual(isScrolledBack(null),false);
    """)

def test_future_projection_wiring():
    src=open(os.path.join(CORE,'analysis_chart.py')).read()
    # Whitespace lives on its own invisible overlay-scale series,
    # never the candle series (a live update() would throw), and is
    # cleared before candles swap so time formats never mix.
    assert "chart.addLineSeries({{priceScaleId:'future',lastValueVisible:false," in src
    assert 'futureSeries.setData([]);candles.setData(data);' in src
    assert src.count('candles.setData(')==1 and src.count('setBars();')==2  # load + TF switch
    # One slot rule for every cursor: no other x->bar conversion.
    assert src.count('coordinateToLogical(x)')==1
    assert src.count('coordinateToLogical(')==1
    assert 'Math.min(data.length-1,Math.round' not in src
    # Aim cursor and drags may stand on a future slot; price snap
    # needs a candle, OHLC blanks without one.
    assert 'return{{idx:idx,logical:idx,time:epochAtBarIdx(idx),' in src
    assert 'if(r&&!ctrlDown){{let bd=1e9;' in src
    assert 'snapBarIdx(rayDrag.before.a.idx+shift)' in src
    assert 'if(!r){{lastOhlcT=null;' in src
    assert "if(data.length&&an.time>dataEpochs[data.length-1])return '?';" in src
    # Date pill reads the slot's bar start for hover and aim.
    assert src.count('paintDatePill(ctx,')==3  # def + hover + aim
    assert 'epochLabel(epochAtBarIdx(idx))' in src
    # Unmitigated FVG reaches the axis, mitigated keeps its end.
    assert 'const boxRight=b.mitigated?x2+spacing:PW;' in src

def _render_js(**kwargs):
    h=ac.render('ETHUSDT','1d',rows,**kwargs)
    return h,re.findall(r'<script>(.*?)</script>',h,re.S)[-1]

def _cut(js,start,end):
    i=js.index(start);return js[i:js.index(end,i)]

def test_trend_1d_blue():
    # Tony Dec 24 2026: computed 1d trends blue, drawings white.
    assert ac.LINE_COLORS['1d']=='rgba(33,150,243,0.9)'
    h,js=_render_js()
    assert '"color": "rgba(33,150,243,0.9)"' in js
    assert "'rgba(209,212,220,0.65)':'#ffffff')" in js  # hand drawings

def test_search_favorites_first():
    # Tony Dec 24 2026: "b" is BTCUSDT, although BUSDT is the exact
    # bare-base match. The render mirror must agree with core.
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
    _,js=_render_js(catalog_entries=entries)
    want={q:core(q) for q in ('','b','bnb','et','sol','bitcoin','zzz')}
    subprocess.run(['node','-e','\n'.join([
        "const assert=require('assert');",
        _cut(js,'const FAVORITES=','// Price precision'),
        _cut(js,'const CATALOG=','const pane='),
        _cut(js,'function tickerTier','function renderTickerList'),
        'const want='+json.dumps(want)+';',
        'for(const q in want)assert.deepStrictEqual(tickerResults(q).map(e=>e.symbol),want[q],q);'])],check=True)

def test_typing_search():
    # Typing a letter/digit opens the search with it already typed;
    # text fields, shortcuts, and active modes keep their keys.
    _,js=_render_js()
    key=_cut(js,"addEventListener('keydown',e=>{if(e.key==='Control')","addEventListener('keyup'")
    assert 'openTickerPane(e.key.toUpperCase())' in key
    for guard in ('!e.ctrlKey','!e.metaKey','!e.altKey','!e.repeat','!e.isComposing',
                  '!paneOpen','!exitPick','!drawAim',"pane.style.display!=='block'"):
        assert guard in key, guard
    assert 'tickerInput.value=query;renderTickerList(query)' in js
    assert "getElementById('tickerSearch').onclick=()=>openTickerPane('')" in js

def test_rsi_math():
    # Rendered JS vs an independent Wilder RSI, warmup included.
    import json,math
    def wilder(closes,n=14):
        out=[None]*len(closes);g=l=0.0
        for i in range(1,len(closes)):
            up=max(closes[i]-closes[i-1],0);dn=max(closes[i-1]-closes[i],0)
            if i<=n: g+=up/n;l+=dn/n
            else: g=(g*(n-1)+up)/n;l=(l*(n-1)+dn)/n
            if i>=n: out[i]=100-100/(1+g/l)
        return out
    closes=[100+10*math.sin(i*0.7)+i*0.1 for i in range(120)]
    want=wilder(closes);avg=sum(want[-14:])/14
    _,js=_render_js()
    math_js=_cut(js,'const RSI_PERIOD=','const rsiPane=')
    subprocess.run(['node','-e','\n'.join([
        "const assert=require('assert');",math_js,
        'const closes='+json.dumps(closes)+',want='+json.dumps(want)+';',
        """const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6,a+' vs '+b);
        const got=wilderRsi(closes,RSI_PERIOD);
        assert.strictEqual(got.length,closes.length);
        want.forEach((v,i)=>v===null?assert.strictEqual(got[i],null):near(got[i],v));
        const avg=smaOf(got,RSI_AVG_PERIOD);
        assert.strictEqual(avg[26],null);assert.ok(avg[27]!==null);
        near(avg[avg.length-1],"""+repr(avg)+""");
        // Short history stays blank; one-way and flat series are defined.
        assert.deepStrictEqual(wilderRsi([1,2,3],14),[null,null,null]);
        assert.strictEqual(wilderRsi(Array.from({length:20},(_,i)=>i+1),14)[19],100);
        assert.strictEqual(wilderRsi(new Array(20).fill(5),14)[19],50);
        // Autoscale: 18-82 minimum, grows only when data leaves it.
        assert.deepStrictEqual(rsiScale([]),{lo:18,hi:82});
        assert.deepStrictEqual(rsiScale([45,55,null]),{lo:18,hi:82});
        assert.deepStrictEqual(rsiScale([10,50]),{lo:8,hi:82});
        assert.deepStrictEqual(rsiScale([50,99.5]),{lo:18,hi:100});
        assert.deepStrictEqual(RSI_GUIDES.map(g=>g[0]),[20,50,80]);
        """])],check=True)

def test_rsi_warmup_render():
    # Older closes converge the first drawn bar; none are drawn.
    warm=[100+(i%5) for i in range(60)]
    h,js=_render_js(rsi_warm={'1d':warm})
    ensure=_cut(js,'let rsiVals=','// Cursor in this pane')
    import json
    subprocess.run(['node','-e','\n'.join([
        "const assert=require('assert');const curTf='1d',datasetBarKey=()=>'k';",
        'const data='+json.dumps(rows)+';',
        _cut(js,'const RSI_WARMUP=','// Automatic TPT'),
        _cut(js,'const RSI_PERIOD=','const rsiPane='),ensure,
        """ensureRsi();
        assert.strictEqual(rsiVals.length,3);assert.strictEqual(rsiAvgVals.length,3);
        assert.ok(rsiVals.every(v=>v!==null)&&rsiAvgVals.every(v=>v!==null));
        const before=rsiVals[2];data[2].close=90;ensureRsi();  // live candle moves
        assert.ok(rsiVals[2]<before);"""])],check=True)
    # Fetch walks backward in chunks, oldest first, and stops.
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

def test_rsi_pane_wiring():
    h,js=_render_js()
    open('/tmp/chart-rsi.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-rsi.js'],check=True)
    # Off by default; Avg hidden until RSI is on, then remembered.
    assert '<input type="checkbox" id="rsiToggle"> RSI' in h
    assert 'id="rsiAvgLabel" style="display:none"' in h
    assert "getElementById('rsiAvgLabel').style.display=rsiOn?'':'none'" in js
    assert "localStorage.setItem('rsiPrefs'" in js
    # Quarter-height pane that collapses; the price chart gives way.
    assert '--rsiH:calc((100vh - 96px)*.25)' in h
    assert 'body.rsi.rsiCollapsed{--rsiH:28px}' in h
    assert 'innerHeight-96-rsiPane.offsetHeight' in js
    pane=_cut(js,'// RSI lower pane','// Make setup')
    # 20/50/80 only, dashed, no 30/70 and no shaded band.
    assert not re.search(r'\b(30|70)\b',pane)
    paint=_cut(pane,'function paintRsi','function syncRsi')
    assert 'setLineDash([4,4])' in paint and 'ctx.fill()' not in paint
    # Labels only with a cursor up; pills always show current values.
    assert "style.display=cursorUp?'block':'none'" in paint
    assert 'rsiAxisPill(ctx,p.y,p.v.toFixed(2),p.color' in paint
    # The RSI cursor stands on bar slots like every other cursor.
    assert 'hoverIdx=snapBarIdx(fractionalLogicalAt(' in pane
    # Gestures here never select or draw; wheel is the shared one.
    for call in ('selectAt(','drawDown(','confirmAimAnchor(','drawings.push('):
        assert call not in pane, call
    assert "for(const el of [chartEl2,rsiPane])el.addEventListener('wheel'" in js

def test_slide_to_pick_render():
    # Tony Dec 24 2026, ADR slide-to-pick.
    h,js=_render_js()
    open('/tmp/chart-slide.js','w').write(js)
    subprocess.run(['node','--check','/tmp/chart-slide.js'],check=True)
    assert '<div id="qsCol" aria-hidden="true"><div id="qsRows"></div><div id="qsName"></div></div>' in h
    assert "['1w','1d','4h','1h','30m'].filter(" in js  # bottom-to-top
    assert "concat({value:null,label:'All tickers'})" in js
    assert 'QS_SLIDE_PX=10,QS_HOLD_MS=250,QS_ROW_H=48' in js
    wire=_cut(js,'// Slide wiring','function initialRange')
    # Phone layout only, and only the existing switch paths.
    assert wire.index('if(MOBILE){')<wire.index('addEventListener')
    assert "if(qsKind==='tf')loadTf(v);else if(v===null)openTickerPane('');else chooseTicker(v);" in wire
    assert js.count('chooseTicker(e.symbol)')==1
    assert "exitPick?'picking':drawAim?'drawing':pointers.size>0||touchActive?'chart-busy':'none'" in wire
    assert 'Finish or cancel the drawing first.' in wire
    assert "['pagehide','resize','orientationchange']" in wire and "'visibilitychange'" in wire
    # Hint: chevrons on both controls, pill once.
    assert 'Hold and slide up</div>' in h and "'chart.qsHintSeen'" in wire
    assert 'body.m #tickerSearch,body.m .tfBtn.active{background-image:url(' in h
    # Taps keep their own handlers.
    assert 'b.onclick=()=>loadTf(b.dataset.tf)' in js

def test_slide_to_pick_machine():
    # The rendered transitions, run in node: Space quickswitch.test.ts
    # sequences. Column bottom y=800, 48px rows.
    _,js=_render_js()
    subprocess.run(['node','-e','\n'.join([
        "const assert=require('assert'),eq=assert.deepStrictEqual;",
        _cut(js,'const QS_SLIDE_PX=','// Slide wiring'),
        """eq(qsTfRows(['30m','1h','4h','1d','1w']).map(r=>r.value),['1w','1d','4h','1h','30m']);
        eq(qsTfRows(['1d','4h']).map(r=>r.value),['1d','4h']);  // embedded only
        const favs=['BTCUSDT','ETHUSDT','LTCUSDT','XRPUSDT','MES1!'];
        eq(qsTickerRows(favs).map(r=>r.label),['BTC','ETH','LTC','XRP','MES1!','All tickers']);
        eq(qsTickerRows(favs).map(r=>r.value),[...favs,null]);
        const geom={left:90,right:150,bottom:800,rowH:48,count:5};
        const down=(o={})=>qsDown({k:'idle'},{id:1,touch:true,x:120,y:820,now:0,guard:'none',...o});
        const move=(g,x,y,id=1)=>qsMove(g,{id:id,x:x,y:y,geom:geom});
        const hold=(g,now)=>qsHold(g,{now:now,x:120,y:820,geom:geom});
        const up=(g,x,y,o={})=>qsUp(g,{id:1,x:x,y:y,geom:geom,current:2,...o});
        // Geometry: rows, top overshoot, sideways slack, below, garbage.
        eq([799,752,751,632,560,540,500,801].map(y=>qsRowAt(geom,120,y)),[0,1,1,3,4,4,null,null]);
        eq([30,70,178,220,NaN].map(x=>qsRowAt(geom,x,680)),[null,2,2,null,null]);
        // Taps: quick, slow with drift, hold-open never slid. Mouse never slides.
        eq(up(down().g,120,820).effect,'tap');
        eq(move(down().g,124,811).effect,'ignore');
        eq(move(down().g,120,810).effect,'open');  // exactly 10px
        eq(hold(down().g,249).effect,'ignore');
        const held=hold(down().g,250);eq(held.effect,'open');
        eq([up(held.g,120,820).effect,up(held.g,120,820).suppressClick],['tap',false]);
        eq(down({touch:false}).effect,'ignore');
        // Every row reachable; current row keeps; release point decides.
        const open=move(down().g,120,780).g;eq(open.highlight,0);
        [776,728,680,632,584].forEach((y,i)=>{const r=up(open,120,y);
        eq([r.effect,r.index,r.suppressClick,r.g.k],[i===2?'keep':'choose',i,true,'idle']);
        eq(up(r.g,120,y).effect,'ignore');});  // once
        eq(up(open,120,776,{current:-1}).effect,'choose');  // not a favorite
        // Away, back down, lost touch cancel; other pointers cannot drive.
        for(const [x,y,o] of [[260,680],[120,820],[120,584,{lost:true}]]){
        const r=up(open,x,y,o);eq([r.effect,r.suppressClick],['cancel',true]);}
        eq(up(down().g,120,820,{lost:true}).effect,'cancel');
        eq(move(open,120,584,2).effect,'ignore');eq(up(open,120,584,{id:2}).effect,'ignore');
        // Drawing: notice once on slide or full hold, tap still taps.
        const dr=down({guard:'drawing'}).g,n=move(dr,120,780);
        eq([n.effect,n.g.k],['notice-drawing','blocked']);
        eq(move(n.g,120,584).effect,'ignore');eq(up(n.g,120,584).effect,'cancel');
        eq(hold(dr,100).effect,'ignore');eq(hold(dr,250).effect,'notice-drawing');
        eq(up(dr,120,820).effect,'tap');
        for(const guard of ['picking','chart-busy']){const b=move(down({guard:guard}).g,120,584);
        eq([b.effect,b.g.k,up(b.g,120,584).effect],['ignore','blocked','cancel']);}"""])],check=True)

def test_slide_to_pick_wiring():
    # The rendered wiring on a stub DOM: events in, switches out.
    _,js=_render_js()
    subprocess.run(['node','-e','\n'.join([
        """const assert=require('assert'),eq=assert.deepStrictEqual;
        const emitter=o=>{const L={};o.addEventListener=(t,f)=>(L[t]=L[t]||[]).push(f);
        o.emit=(t,e)=>(L[t]||[]).forEach(f=>f({type:t,preventDefault(){},stopPropagation(){e.stopped=true;},...e}));return o;};
        const els={},make=id=>els[id]=emitter({id:id,style:{},children:[],classList:{remove(){}},
        appendChild(c){this.children.push(c);},set textContent(v){this._t=v;this.children=[];},get textContent(){return this._t;},
        closest(s){return s==='.tfBtn'&&this.tf?this:null;},setPointerCapture(){},
        getBoundingClientRect(){return{left:100,top:808,width:40};}});
        const doc=emitter({visibilityState:'visible',getElementById:id=>els[id]||make(id),createElement:()=>({style:{}})});
        const tfb=make('tfb');tfb.tf=true;doc.querySelectorAll=()=>[tfb];
        const win=emitter({});globalThis.document=doc;globalThis.addEventListener=win.addEventListener;
        const store={};Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=v;}}});
        const timers=[];globalThis.setTimeout=(f,ms)=>timers.push({f:f,ms:ms});globalThis.clearTimeout=()=>{};
        let clock=0;Object.defineProperty(globalThis,'performance',{configurable:true,value:{now:()=>clock}});
        const MOBILE=true,DATASETS={'30m':1,'1h':1,'4h':1,'1d':1,'1w':1},FAVORITES=['BTCUSDT','ETHUSDT'];
        let curTf='4h',shownTicker='ETHUSDT',exitPick=null,drawAim=null,touchActive=false,lastOhlcT=1;const pointers=new Map(),calls=[];
        const loadTf=t=>calls.push('tf:'+t),chooseTicker=s=>calls.push('sym:'+s),openTickerPane=q=>calls.push('search:'+q);""",
        _cut(js,'const QS_SLIDE_PX=','function initialRange'),
        """const col=els.qsCol,press=(el,o={})=>{const e={pointerId:1,pointerType:'touch',clientX:120,clientY:820,...o};
        win.emit('pointerdown',e);el.emit('pointerdown',{...e,currentTarget:el});};
        const slide=y=>win.emit('pointermove',{pointerId:1,clientX:120,clientY:y});
        const lift=y=>win.emit('pointerup',{pointerId:1,clientX:120,clientY:y});
        const click=el=>{const e={target:el};els.bar.emit('click',e);return !e.stopped;};
        const took=()=>calls.splice(0);
        eq(els.qsHint.style.display,'flex');
        // Slide over rows: nothing until release, then one switch.
        press(tfb);slide(780);slide(584);
        eq(col.style.display,'block');eq(els.qsRows.children.map(c=>c.textContent),['30m','1h','4h','1d','1w']);
        eq(els.qsName.textContent,'30m');eq(took(),[]);lift(584);
        eq(took(),['tf:30m']);eq(col.style.display,'none');eq(click(tfb),false);eq(click(tfb),true);
        eq([els.qsHint.style.display,store['chart.qsHintSeen']],['none','1']);
        press(tfb);slide(680);lift(680);eq(took(),[]);  // current row
        const tk=els.tickerSearch;
        press(tk);slide(776);eq(els.qsRows.children.map(c=>c.textContent),['All tickers','ETH','BTC']);
        lift(776);eq(took(),['sym:BTCUSDT']);
        press(tk);slide(680);lift(680);eq(took(),['search:']);
        // Tap and mouse fall through to the control's own click.
        press(tfb);lift(820);eq(click(tfb),true);
        press(tfb,{pointerType:'mouse'});slide(584);lift(584);eq(took(),[]);eq(click(tfb),true);
        // Hold opens at 250ms.
        timers.length=0;clock=1000;press(tfb);clock=1255;timers[0].f();
        eq(col.style.display,'block');lift(820);eq(click(tfb),true);
        // Interrupts cancel, and the next slide works.
        const cuts=[()=>win.emit('pointerdown',{pointerId:2}),()=>win.emit('resize',{}),
        ()=>win.emit('orientationchange',{}),()=>win.emit('pagehide',{}),
        ()=>{doc.visibilityState='hidden';doc.emit('visibilitychange',{});doc.visibilityState='visible';}];
        for(const cut of cuts){press(tfb);slide(584);cut();eq(col.style.display,'none');lift(584);eq(took(),[]);
        press(tfb);slide(584);lift(584);eq(took(),['tf:30m']);}
        // Guards never open the column; only drawing says why.
        drawAim={};press(tfb);slide(584);eq(els.ohlc.textContent,'Finish or cancel the drawing first.');
        eq([col.style.display,lastOhlcT],['none',null]);lift(584);eq(took(),[]);drawAim=null;els.ohlc.textContent='';
        exitPick={};press(tfb);slide(584);lift(584);exitPick=null;
        pointers.set(9,{});press(tfb);slide(584);lift(584);pointers.clear();
        eq([took(),els.ohlc.textContent,col.style.display],[[],'','none']);"""])],check=True)

if __name__=='__main__':
    test_slide_to_pick_render();test_slide_to_pick_machine();test_slide_to_pick_wiring()
    test_trend_1d_blue();test_search_favorites_first();test_typing_search();test_rsi_math();test_rsi_warmup_render();test_rsi_pane_wiring()
    test_theme_objects();test_fvg_after_third();test_open_idx();test_open_levels_equal_open_engulf();test_render_invariants();test_fixture_invariants();test_symbols();test_favorites_and_dataset();test_catalog_search_precision();test_shift_wheel_pan();test_deep_zoom_four_candles();test_ctrl_wheel_anchored_zoom();test_live_candle_first_30m();test_drawing_menu_trash_only();test_mobile_tv_gestures();test_sticky_cursor();test_static_drawings_localstorage();test_make_setup();test_setup_overlay();test_tpt_setup_overlay_import();test_exit_pick_on_chart();test_pane_clip_and_margins();test_perf_batches_1_to_4();test_labels_center_drawing_undo();test_no_loading_text_fade_only_pinned();test_to_current_and_reset_view();test_tp_sl_percent_label_pinned();test_future_slots_and_horizontal_snap();test_return_button_history_only();test_future_projection_wiring();print('all chart tests pass')
