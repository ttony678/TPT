// Privileged host handler: the Space consumes the core chart engine
// directly. No calculations are ported or duplicated here; this glue
// only calls core functions and returns their output as JSON.
// Core: {{TPT_DIR}}/chart/core/analysis_chart.py + theme.json
// (packaged into the TPT repo Dec 20 2026, PR #71 / ADR-0026;
// the old {{HOME}}/workspace/tools/chart tree is no longer read).
// Changes land in core first; the Space picks them up on next fetch.
// Chart user data (drawings/setups/prefs/cache) likewise lives in
// core chart_store.py over $TPT_HOME/chart files (Dec 20 2026
// unwind, ADR chart-data-home); this glue only forwards ops.
// Storage/sync rules: chart/README.md in the TPT repo.
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import {
definePrivilegedContracts,
definePrivilegedHandlers,
z,
} from "@hatch/space-sdk";

export const privileged = definePrivilegedContracts({
  coreChart: {
    request: z.object({
      symbol: z.string().regex(/^[A-Z0-9!]{2,20}$/),
      tf: z.enum(["30m", "1h", "4h", "1d", "1w"]),
      limit: z.number().int().min(10).max(500),
      // Lazy indicators (Tony Dec 20 2026): only selected
      // server groups compute in core. rows, when present,
      // are the period-current cached bars: a toggle-on
      // computes just the missing group from them, no
      // upstream candle refetch.
      indicators: z
        .array(z.enum(["fvg", "trends", "opens"]))
        .optional(),
      // Chunked history prepend (Tony Dec 21 2026): before =
      // oldest loaded bar epoch; core fetches the older
      // chunk (Bitunix endTime), merges with rows, and
      // computes only the selected groups over the merged
      // set. Absent with rows = toggle-on/recompute only.
      before: z.number().int().positive().optional(),
      rows: z
        .array(
          z.object({
            time: z.union([z.string(), z.number()]),
            open: z.number(),
            high: z.number(),
            low: z.number(),
            close: z.number(),
          }),
        )
        .optional(),
    }),
    response: z.object({ dataset: z.object({
  data: z.array(
    z.object({
      time: z.union([z.string(), z.number()]),
      open: z.number(),
      high: z.number(),
      low: z.number(),
      close: z.number(),
    }),
  ),
  fvg: z.array(
    z.object({
      start: z.union([z.string(), z.number()]),
      end: z.union([z.string(), z.number()]),
      lo: z.number(),
      hi: z.number(),
      bull: z.boolean(),
      mitigated: z.boolean(),
    }),
  ),
  lines: z.array(
    z.object({
      kind: z.enum(["high", "low"]),
      touches: z.number(),
      broken: z.boolean(),
      invalidated: z.boolean(),
      x1: z.union([z.string(), z.number()]),
      y1: z.number(),
      x2: z.union([z.string(), z.number()]),
      y2: z.number(),
      slope: z.number(),
    }),
  ),
  opens: z.array(
    z.object({
      start: z.union([z.string(), z.number()]),
      idx: z.number(),
      price: z.number(),
      bull: z.boolean(),
    }),
  ),
  color: z.string(),
  // Which groups core actually computed + the closed-bar
  // cache key they were computed for (lazy indicators).
  computedIndicators: z.array(z.enum(["fvg", "trends", "opens"])),
  barKey: z.string(),
}), theme: z.record(
  z.string(),
  z.object({ hex: z.string(), opacity: z.number() }),
),
    // Legacy core only: current core sends no favorites here
    // (coreWatchlist serves them), and nothing reads this.
    favorites: z.array(z.string()).optional(),
    // Catalog quotePrecision for this symbol (spot wins), so
    // tiny prices never render as 0.00. Core-owned.
    precision: z.number().int().min(0).max(12),
    history: z
      .object({
        added: z.number().int().nonnegative(),
        before: z.number().int().positive(),
        oldestEpoch: z.number().int().positive(),
        loaded: z.number().int().nonnegative(),
        exhausted: z.boolean(),
        capped: z.boolean(),
      })
      .nullable()
      .optional() }),
    timeoutMs: 35000,
  },
  // 1s live tick (Tony Dec 20 2026): core live_tick() is last
  // price only (61B upstream); reconcile adds the single latest
  // closed 30m bar once per 30m close for exact live high/low.
  // Client pauses while hidden and backs off on errors.
  coreLivePrice: {
    request: z.object({
      symbol: z.string().regex(/^[A-Z0-9!]{2,20}$/),
      reconcile: z.boolean(),
    }),
    response: z.object({
      price: z.number().positive(),
      sub: z
        .object({
          time: z.union([z.string(), z.number()]),
          open: z.number(),
          high: z.number(),
          low: z.number(),
          close: z.number(),
        })
        .nullable(),
    }),
    timeoutMs: 15000,
  },
  // Many last prices in one core process: core prices() runs a
  // few fetches at a time under one deadline. null = no price
  // for that symbol; it never fails the batch.
  corePrices: {
    request: z.object({
      symbols: z
        .array(z.string().regex(/^[A-Z0-9!]{2,20}$/))
        .min(1)
        .max(50),
    }),
    response: z.object({
      prices: z.record(z.string(), z.number().positive().nullable()),
    }),
    timeoutMs: 20000,
  },
  // All Bitunix tickers (Tony Dec 20 2026): core catalog
  // fetch/merge/cache/search/precision; the Space only forwards
  // the query and renders core's ranked results, favorites
  // pinned. Catalog cache is $TPT_HOME/chart/catalog.json,
  // regenerable, stale served labeled on fetch failure.
  coreSearch: {
    request: z.object({ query: z.string().max(30) }),
    response: z.object({
      results: z.array(
        z.object({
          symbol: z.string(),
          base: z.string(),
          quote: z.string(),
          name: z.string().nullable(),
          precision: z.number().int().min(0).max(12),
          spot: z.boolean(),
          futures: z.boolean(),
          favorite: z.boolean(),
        }),
      ),
      total: z.number().int().nonnegative(),
      favorites: z.array(z.string()),
      count: z.number().int().nonnegative(),
      stale: z.boolean(),
      error: z.string().nullable(),
      asOf: z.string().nullable(),
    }),
    timeoutMs: 30000,
  },
  // One user's watchlist symbols, core-owned. Separate from
  // coreChart because chart payloads are cached for everyone.
  // Stub until W1: core returns the starting five to any user.
  coreWatchlist: {
    request: z.object({ user: z.string().min(1) }),
    response: z.object({ symbols: z.array(z.string()) }),
    timeoutMs: 15000,
  },
  // Ellipsis management pane, read-only v1 (Tony Dec 20 2026):
  // active setups read straight from the TPT setup files (truth,
  // not the chart's setup copies in the Space DB), under
  // $TPT_HOME/setups since the Dec 20 2026 cutover (TPT ADR-0025;
  // legacy repo data/ retained but never read). Top-level
  // files only: completed/ never shows. Wording
  // reuses TPT's own journal helpers (trigger_term,
  // exit_description, format_price) and max-wait expiry, so the
  // pane cannot drift from the monitor/journal language. No
  // venue reads, no writes: edit/delete stay a separate decision.
  // Bridge (Dec 20 2026): the host fs is not the VM fs, so
  // $TPT_HOME/setups (and the TPT repo) do not exist on the
  // host and the pane broke after the cutover/repoint. This
  // reader still wins when real host setup files exist
  // (future TPT-hosted chart); until then actions.ts falls
  // back to rows mirrored into the Space DB by the agent
  // (scripts/tpt_setups_rows.py formats on the VM with the
  // same helpers; keep the two formatters in step). Both
  // paths carry generatedAt/sourceHash/trigger freshness
  // metadata (lib/setup_mirror.py, ADR-0028): a mirror is
  // labeled STALE in the pane and on the chart, never
  // silently old. Rows also carry overlay geometry
  // (ADR-0029) so active setups paint on the chart
  // automatically; geometry only, no size/P&L field exists.
  tptSetups: {
    request: z.object({}),
    response: z.object({
      setups: z.array(
        z.object({
          id: z.string(),
          symbol: z.string(),
          chartSymbol: z.string().nullable(),
          venue: z.string(),
          direction: z.string(),
          status: z.string(),
          timeframe: z.string().nullable(),
          triggerText: z.string(),
          entryPriceText: z.string().nullable(),
          tpText: z.string().nullable(),
          tpPct: z.number().nullable(),
          slText: z.string().nullable(),
          exitText: z.string().nullable(),
          sizeText: z.string().nullable(),
          leverageText: z.string().nullable(),
          category: z.string().nullable(),
          origin: z.string().nullable(),
          createdAt: z.string().nullable(),
          expiresAt: z.string().nullable(),
          note: z.string().nullable(),
          overlay: z
            .object({
              state: z.enum(["live", "watching"]),
              status: z.string(),
              direction: z.enum(["long", "short"]),
              timeframe: z.string().nullable(),
              entryKind: z
                .enum([
                  "line",
                  "line_limit",
                  "limit",
                  "trigger_price",
                  "market",
                ])
                .nullable(),
              entryPrice: z.number().positive().nullable(),
              entryTime: z.number().positive().nullable().optional(),
              entryLine: z
                .object({
                  a: z.object({
                    time: z.number().positive(),
                    price: z.number().positive(),
                  }),
                  b: z.object({
                    time: z.number().positive(),
                    price: z.number().positive(),
                  }),
                })
                .nullable(),
              lineLimitBufferPct: z.number().min(0).max(100).nullable(),
              tp: z.number().positive().nullable(),
              sl: z.number().positive().nullable(),
              exitPrice: z.number().positive().nullable(),
              exitLine: z
                .object({
                  a: z.object({
                    time: z.number().positive(),
                    price: z.number().positive(),
                  }),
                  b: z.object({
                    time: z.number().positive(),
                    price: z.number().positive(),
                  }),
                })
                .nullable(),
              exitTimeframe: z.string().nullable(),
            })
            .nullable()
            .optional(),
        }),
      ),
      unreadable: z.number().int().nonnegative(),
      // Freshness metadata (ADR-0028): when the snapshot was
      // taken, the canonical hash of the exact active setup
      // file bytes formatted, and what triggered the read.
      // The Manage pane labels a mirror STALE from these
      // instead of silently aging.
      generatedAt: z.string(),
      sourceHash: z.string(),
      trigger: z.string(),
    }),
    timeoutMs: 15000,
  },
  // Chart data store (Dec 20 2026 unwind): drawings, chart setup
  // copies, prefs, and the candle cache live as user files under
  // $TPT_HOME/chart (drawings.json/setups.json/prefs.json/cache.db),
  // owned by core chart_store.py. The Space forwards one op plus
  // boundary-validated args; business rules and file layout are
  // core's. `seed` is the one-time Space DB snapshot, applied by
  // the store per absent file only (migration until cutover is
  // verified, then the seed plumbing comes out).
  chartStore: {
    request: z.object({
      op: z.enum([
        "getLastView",
        "saveLastView",
        "getIndicatorPrefs",
        "saveIndicatorPrefs",
        "listDrawings",
        "createDrawing",
        "updateDrawing",
        "deleteDrawing",
        "clearDrawings",
        "listSetups",
        "saveSetup",
        "deleteSetup",
        "importLiveTrade",
        "closeLiveTrade",
        "cacheGet",
        "cachePut",
        "status",
        // Host/VM bridge (Dec 20 2026): host fs is not the VM fs,
        // so mirror files cross as action payloads, hash-guarded
        // in core. See chart_store.py / chart_sync.py.
        "exportFiles",
        "importFiles",
      ]),
      args: z.record(z.string(), z.unknown()),
      seed: z.record(z.string(), z.unknown()).optional(),
    }),
    response: z.object({
      result: z.record(z.string(), z.unknown()),
    }),
    timeoutMs: 15000,
  },
});

// Core resolution: the verbatim synced copy in server/src/core/
// wins (scripts/sync-core.sh, byte-identical to chart/core/). The
// workspace core is only a fallback: it can lag the synced
// copy while a core change is uncommitted (chunked history
// prepend, Dec 21 2026: history_payload exists in the synced
// copy before it lands in {{TPT_DIR}}), and shadowing it
// broke getChartHistory wherever the workspace is mounted.
function coreDir(): string {
  const bundleDir = dirname(fileURLToPath(import.meta.url));
  const candidates = [
    join(bundleDir, "..", "src", "core"),
    join(process.cwd(), "server", "src", "core"),
    join(bundleDir, "core"),
    join("{{TPT_DIR}}", "chart", "core"),
  ];
  for (const dir of candidates) {
    if (existsSync(join(dir, "analysis_chart.py"))) return dir;
  }
  throw new Error(
    "Core chart engine not found in workspace or synced copy (server/src/core). Run scripts/sync-core.sh.",
  );
}

// Glue only, minimum logic outside core: pass symbol/tf/limit into
// core and return core's own dataset() and THEME. No payload
// construction, watchlist, or error judgment is mirrored here;
// core owns all three. The tick and watchlist modes likewise
// return core live_tick() and watchlist() verbatim.
const CORE_SCRIPT = `
import sys, os, json
req = json.load(sys.stdin)
core = req['coreDir']
if not os.path.isfile(os.path.join(core, 'analysis_chart.py')):
    raise SystemExit('core chart engine not found at ' + core)
sys.path.insert(0, core)
import analysis_chart as ac
if req.get('mode') == 'tick':
    json.dump(ac.live_tick(req['symbol'], req['reconcile']), sys.stdout)
elif req.get('mode') == 'prices':
    json.dump({'prices': ac.prices(req['symbols'])}, sys.stdout)
    # A fetch hung past the core deadline would hold normal
    # exit (thread join) until runCore kills the whole batch.
    sys.stdout.flush()
    os._exit(0)
elif req.get('mode') == 'search':
    json.dump(ac.search_catalog(req['query']), sys.stdout)
elif req.get('mode') == 'watchlist':
    json.dump({'symbols': ac.watchlist(req.get('user'))}, sys.stdout)
elif req.get('rows') and req.get('before'):
    # History prepend: older chunk + merge + selected groups
    # over the merged rows, all core-owned.
    json.dump(ac.history_payload(req['symbol'], req['tf'],
                                 req['before'], req['rows'],
                                 req.get('indicators'),
                                 req['limit']),
              sys.stdout)
elif req.get('rows'):
    # Toggle-on: compute only the missing selected group(s)
    # from the cached bars; candles/theme/precision ride
    # along so the response shape is unchanged.
    rows = req['rows']
    json.dump({'dataset': ac.dataset(req['tf'], rows,
                                     req.get('indicators'),
                                     req['symbol']),
               'theme': ac.THEME,
               # actions keeps the cached catalog precision;
               # this derived value only fills the shape.
               'precision': ac.derive_precision(
                   rows[-1]['close'])}, sys.stdout)
else:
    json.dump(ac.chart_payload(req['symbol'], req['tf'], req['limit'],
                               req.get('indicators')),
              sys.stdout)
`;

function runCore<T>(args: Record<string, unknown>, timeout: number): Promise<T> {
  return new Promise((resolve, reject) => {
    const child = execFile(
      "python3",
      ["-c", CORE_SCRIPT],
      {
        timeout,
        maxBuffer: 8 * 1024 * 1024,
        // Packaged core dropped the deployment-path guard
        // (ADR-0026): catalog cache resolves $TPT_HOME/chart
        // env-or-generic, so pin the deployment home like the
        // store child below.
        env: { ...process.env, TPT_HOME: deploymentHome() },
      },
      (error, stdout, stderr) => {
        if (error) {
          const detail = String(stderr || error.message)
            .trim()
            .split("\n")
            .pop()
            ?.replace(/^ValueError:\s*/, "");
          reject(new Error(detail || "Core chart engine failed."));
          return;
        }
        try {
          resolve(JSON.parse(stdout) as T);
        } catch {
          reject(new Error("Core chart engine returned unreadable output."));
        }
      },
    );
    try {
      child.stdin?.end(JSON.stringify({ ...args, coreDir: coreDir() }));
    } catch (e) {
      child.kill();
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

// TPT_HOME cutover (Dec 20 2026, TPT PR #70 / ADR-0025): setup
// files live under $TPT_HOME/setups, never the legacy repo data/.
// Resolution mirrors TPT lib/paths.py: env TPT_HOME when set and
// non-empty (~ expands), else the generic ~/tpt_user_files. It is
// inlined rather than imported because the privileged host's fs
// view lagged the cutover (lib/paths.py not importable there,
// verified Dec 20 2026); journal/setup imports below are the
// pre-cutover ones. Crons export TPT_HOME; the Space host process
// may not, so when the env var is unset the deployment home
// ({{TPT_HOME}}) wins over the generic default.
const TPT_SCRIPT = `
import sys, os, json, glob
from datetime import datetime, timezone
req = json.load(sys.stdin)
tpt = req['tptDir']
tpt_home = (os.environ.get('TPT_HOME') or '').strip()
if not tpt_home:
    deployment_home = req.get('deploymentHome') or ''
    tpt_home = (deployment_home if deployment_home and
                os.path.isdir(deployment_home) else '~/tpt_user_files')
tpt_home = os.path.abspath(os.path.expanduser(tpt_home))
os.environ['TPT_HOME'] = tpt_home
setups_root = os.path.join(tpt_home, 'setups')
if not os.path.isdir(setups_root):
    raise SystemExit('setup files not found at ' + setups_root +
                     ' (TPT_HOME=' + tpt_home + ')')
# Entries: (venue, filename, raw bytes or None if unreadable).
# Bytes, not text: the source hash covers exactly what is
# formatted here (ADR-0028), with no newline translation.
entries = []
for venue in ('bitunix', 'ibkr'):
    for path in sorted(glob.glob(
            os.path.join(setups_root, venue, '*.json'))):
        try:
            with open(path, 'rb') as fh:
                entries.append((venue, os.path.basename(path),
                                fh.read()))
        except Exception:
            entries.append((venue, os.path.basename(path), None))
sys.path.insert(0, os.path.join(tpt, 'lib'))
sys.path.insert(0, tpt)
from journal import lib
from journal.render import trigger_term
from setup import parse_max_wait, parse_iso
import setup_mirror

TERMINAL = {'closed_past_target', 'closed_exit', 'closed_tp',
            'closed_other', 'closed_manual', 'trigger_failed',
            'expired', 'discarded'}

def text(v):
    return v if isinstance(v, str) and v else None

def num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


# Overlay geometry (ADR-0029): entry/TP/SL/exit only, no size,
# margin, leverage, quantity, or P&L field exists in the shape.
# Malformed anchors paint no line (TP/SL/exit still paint);
# geometry is never guessed. Keep in step with the other
# formatter (scripts/tpt_setups_rows.py / privileged.ts).
def pos(v):
    n = num(v)
    return n if n is not None and n > 0 else None

def overlay_anchor(v):
    if not isinstance(v, dict):
        return None
    price = pos(v.get('price'))
    if price is None:
        return None
    try:
        dt = datetime.strptime(str(v.get('time_utc')),
                               '%Y-%m-%d %H:%M').replace(
                                   tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    return {'time': dt.timestamp(), 'price': price}

def overlay_line(cfg):
    if not isinstance(cfg, dict):
        return None
    a = overlay_anchor(cfg.get('anchor1'))
    b = overlay_anchor(cfg.get('anchor2'))
    if a is None or b is None:
        return None
    return {'a': a, 'b': b}

def overlay_entry_time(s, status):
    # Exact fill epoch seconds, only when the setup file
    # records one and the setup is live. TPT reads the venue
    # fill time at detection but never persists it, so this
    # is null for every current setup and the chart anchors
    # the entry ray at the entry line's initial anchor
    # candle instead; order_checked_at/created are bounds,
    # never dressed up as the fill. Keep in step with the
    # other formatter.
    if status != 'in_trade':
        return None
    for key in ('entry_time', 'filled_at', 'fill_time'):
        v = s.get(key)
        n = num(v)
        if n is not None and n > 0:
            # Epoch milliseconds vs seconds.
            return n / 1000.0 if n > 1e12 else n
        if isinstance(v, str) and v:
            try:
                return parse_iso(v).timestamp()
            except Exception:
                continue
    return None

def overlay_for(s, status, direction):
    if direction not in ('long', 'short'):
        return None
    entry_kind = 'market'
    entry_line = None
    buffer_pct = None
    entry_price = None
    if s.get('line_limit') is not None:
        entry_kind = 'line_limit'
        entry_line = overlay_line(s.get('line_limit'))
        cfg = s.get('line_limit')
        buf = num(cfg.get('buffer_pct')) if isinstance(cfg, dict) else None
        buffer_pct = buf if buf is not None and 0 <= buf < 100 else 0.0
        entry_price = pos(s.get('line_limit_price'))
    elif s.get('line') is not None:
        entry_kind = 'line'
        entry_line = overlay_line(s.get('line'))
    elif s.get('limit_price') is not None:
        entry_kind = 'limit'
        entry_price = pos(s.get('limit_price'))
    elif s.get('trigger_price') is not None:
        entry_kind = 'trigger_price'
        entry_price = pos(s.get('trigger_price'))
    if status == 'in_trade':
        # The fill is the live entry; never dress a resting
        # price up as a fill when entry_price is missing.
        entry_price = pos(s.get('entry_price'))
    ex = s.get('exit') if isinstance(s.get('exit'), dict) else {}
    tf = text(s.get('timeframe'))
    exit_tf = text(ex.get('timeframe')) or tf
    return {
        'state': 'live' if status == 'in_trade' else 'watching',
        'status': status,
        'direction': direction,
        'timeframe': tf.lower() if tf else None,
        'entryKind': entry_kind,
        'entryPrice': entry_price,
        'entryTime': overlay_entry_time(s, status),
        'entryLine': entry_line,
        'lineLimitBufferPct': buffer_pct,
        'tp': pos(s.get('target')),
        'sl': pos(s.get('stop')),
        'exitPrice': pos(ex.get('price')),
        'exitLine': overlay_line(ex.get('line')),
        'exitTimeframe': exit_tf.lower() if exit_tf else None,
    }

rows = []
unreadable = 0
for venue, name, raw in entries:
        try:
            s = json.loads(raw)
            if not isinstance(s, dict):
                raise ValueError('not an object')
        except Exception:
            unreadable += 1
            continue
        status = text(s.get('status')) or 'unknown'
        if status in TERMINAL:
            continue
        symbol = text(s.get('symbol')) or os.path.splitext(name)[0].upper()
        direction = (text(s.get('direction')) or '').lower()
        target = num(s.get('target'))
        stop = s.get('stop')
        stop_num = num(stop)
        # Entry reference for the TP percentage: the fill when
        # live, else the resting/trigger price it was sized at.
        ref = None
        for key in ('entry_price', 'line_limit_price', 'limit_price',
                    'trigger_price'):
            ref = num(s.get(key))
            if ref is not None:
                break
        tp_pct = None
        if target is not None and ref:
            tp_pct = (target - ref) / ref * 100
            if direction == 'short':
                tp_pct = -tp_pct
        entry_price_text = None
        if status == 'in_trade' and num(s.get('entry_price')) is not None:
            entry_price_text = 'Entry ' + lib.format_price(s['entry_price'])
        elif s.get('line_limit') is not None:
            placed = num(s.get('line_limit_price'))
            entry_price_text = ('Line limit ' + lib.format_price(placed)
                                if placed is not None
                                else 'Line limit not placed yet')
        size = num(s.get('size'))
        size_text = None
        if size is not None:
            unit = text(s.get('size_unit')) or lib.base_symbol(symbol)
            size_text = lib.format_price(size) + (' ' + unit if unit else '')
        lev = num(s.get('leverage'))
        leverage_text = None
        if lev is not None:
            leverage_text = lib.format_price(lev) + 'x'
            if text(s.get('margin_mode')):
                leverage_text += ' ' + s['margin_mode']
        created = text(s.get('created'))
        expires = None
        if status in ('watching', 'trigger_retry') and created:
            try:
                expires = (parse_iso(created) + parse_max_wait(
                    s.get('max_wait'), s.get('timeframe'))).isoformat()
            except Exception:
                expires = None
        try:
            trigger_text = trigger_term(s)
        except Exception:
            trigger_text = text(s.get('trigger')) or 'Market entry'
        try:
            exit_text = lib.exit_description(s, include_anchors=True) or None
        except Exception:
            exit_text = None
        rows.append({
            'id': text(s.get('id')) or os.path.splitext(name)[0],
            'symbol': symbol,
            'chartSymbol': text(s.get('chart_symbol')),
            'venue': text(s.get('venue')) or venue,
            'direction': direction or 'unknown',
            'status': status,
            'timeframe': text(s.get('timeframe')),
            'triggerText': trigger_text,
            'entryPriceText': entry_price_text,
            'tpText': lib.format_price(target) if target is not None else None,
            'tpPct': tp_pct,
            'slText': (lib.format_price(stop_num) if stop_num is not None
                       else None),
            'exitText': exit_text,
            'sizeText': size_text,
            'leverageText': leverage_text,
            'category': text(s.get('category')),
            'origin': text(s.get('origin')),
            'createdAt': created,
            'expiresAt': expires,
            'note': text(s.get('note')),
            'overlay': overlay_for(s, status, direction),
        })
_meta = setup_mirror.payload_metadata('files', entries=entries)
json.dump({'setups': rows, 'unreadable': unreadable,
           'generatedAt': _meta['generated_at'],
           'sourceHash': _meta['source_hash'],
           'trigger': _meta['trigger']}, sys.stdout)
`;

function runTpt<T>(timeout: number): Promise<T> {
  return new Promise((resolve, reject) => {
    const child = execFile(
      "python3",
      ["-c", TPT_SCRIPT],
      {
        timeout,
        maxBuffer: 4 * 1024 * 1024,
        env: { ...process.env, TPT_HOME: deploymentHome() },
      },
      (error, stdout, stderr) => {
        if (error) {
          const detail = String(stderr || error.message).trim().split("\n").pop();
          reject(new Error(`Couldn't read TPT setup files: ${detail}`));
          return;
        }
        try {
          resolve(JSON.parse(stdout) as T);
        } catch {
          reject(new Error("TPT setup reader returned unreadable output."));
        }
      },
    );
    try {
      child.stdin?.end(
        JSON.stringify({
          tptDir: "{{TPT_DIR}}",
          deploymentHome: "{{TPT_HOME}}",
        }),
      );
    } catch (e) {
      child.kill();
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

// Deployment home for user files (Tony Dec 20 2026): this
// deployment's TPT_HOME is {{TPT_HOME}}, beside the
// repo, never the generic ~/tpt_user_files. The privileged host
// process does not reliably inherit TPT_HOME (prod invoke resolved
// chartDir to {{HOME}}/tpt_user_files/chart, Dec 20 2026), and
// packaged core (PR #71 / ADR-0026) removed the deployment-path
// guard entirely: a Space wrapper must set TPT_HOME explicitly.
// So every core child (engine, catalog, setup reader, store) gets
// TPT_HOME in its env: the host's own TPT_HOME when it exports
// one, else this deployment's home pinned, never the generic
// default core would fall back to.
function deploymentHome(): string {
  const host = (process.env.TPT_HOME ?? "").trim();
  return host || "{{TPT_HOME}}";
}

// Chart store glue: run core chart_store.py (live core preferred,
// synced fallback copy otherwise, same resolution as the engine)
// with the op request on stdin. The store answers {ok, result} or
// {ok: false, error} with a user-readable refusal; no store logic
// is mirrored here.
function runChartStore(args: {
  op: string;
  args: Record<string, unknown>;
  seed?: Record<string, unknown>;
}): Promise<{ result: Record<string, unknown> }> {
  return new Promise((resolve, reject) => {
    const script = join(coreDir(), "chart_store.py");
    if (!existsSync(script)) {
      reject(
        new Error(
          "Core chart store not found (chart_store.py). Run scripts/sync-core.sh.",
        ),
      );
      return;
    }
    const child = execFile(
      "python3",
      [script],
      {
        timeout: 12000,
        maxBuffer: 8 * 1024 * 1024,
        env: { ...process.env, TPT_HOME: deploymentHome() },
      },
      (error, stdout, stderr) => {
        if (error) {
          const detail = String(stderr || error.message).trim().split("\n").pop();
          reject(new Error(`Chart data store failed: ${detail}`));
          return;
        }
        try {
          const parsed = JSON.parse(stdout) as {
            ok: boolean;
            result?: Record<string, unknown>;
            error?: string;
          };
          if (!parsed.ok) {
            reject(new Error(parsed.error || "Chart data store refused."));
            return;
          }
          resolve({ result: parsed.result ?? {} });
        } catch {
          reject(new Error("Chart data store returned unreadable output."));
        }
      },
    );
    try {
      child.stdin?.end(JSON.stringify(args));
    } catch (e) {
      child.kill();
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

export const privilegedHandlers = definePrivilegedHandlers(privileged, {
  coreChart(args) {
    return runCore(args, 30000);
  },
  coreLivePrice(args) {
    return runCore({ ...args, mode: "tick" }, 12000);
  },
  corePrices(args) {
    return runCore({ ...args, mode: "prices" }, 15000);
  },
  coreSearch(args) {
    return runCore({ ...args, mode: "search" }, 25000);
  },
  coreWatchlist(args) {
    return runCore({ ...args, mode: "watchlist" }, 12000);
  },
  tptSetups() {
    return runTpt(12000);
  },
  chartStore(args) {
    return runChartStore(args);
  },
});
