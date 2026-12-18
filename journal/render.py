"""Journal HTML rendering: server-side views matching the Direction B
mockup (journal-mockup-b.html). Same CSS, same structure, real data.

The mockup is a client-side SPA; this renders each view as a full page
(server-side). Tabs are links, cards link to the trade detail, message
rows link to the message detail. Images are real <img> tags served from
/images/<file>. No schema, no field lists, no templates section anywhere
in the UI; the outbox schema lives in the design doc only.

No em dashes anywhere in user-facing text.
"""

import html

from journal import lib
from journal.store import count_digest_holdings

CSS = """
:root{
  --bg:#f5f6f8;--card:#fff;--ink:#16191d;--mute:#5d6672;--line:#e1e4e8;
  --win:#0f7a45;--loss:#b3261e;--neutral:#5d6672;--accent:#2b5bd7;
  --chip:#eef0f3;--warn-bg:#fff4d6;--warn-ink:#6b4e00;--ok:#0f7a45;--bad:#b3261e;
}
@media (prefers-color-scheme:dark){
  :root{--bg:#0f1114;--card:#181b20;--ink:#eceff3;--mute:#9aa3ae;--line:#2a2f36;
  --win:#4cc38a;--loss:#ff7b72;--neutral:#9aa3ae;--accent:#7aa2ff;--chip:#242932;
  --warn-bg:#3a2f0b;--warn-ink:#f1d98a;--ok:#4cc38a;--bad:#ff7b72}
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding-bottom:calc(72px + env(safe-area-inset-bottom))}
header.top{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 14px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header.top h1{font-size:17px;margin:0}
.sync{margin-left:auto;font-size:12px;color:var(--mute)}
.sync b{color:var(--warn-ink);background:var(--warn-bg);padding:1px 6px;border-radius:6px;font-weight:600}
nav.tabs{display:flex;gap:4px}
nav.tabs a,nav.bottom a{font:inherit;border:0;background:none;color:var(--mute);cursor:pointer;text-decoration:none}
nav.tabs a{padding:6px 12px;border-radius:8px;font-size:14px}
nav.tabs a.on{background:var(--chip);color:var(--ink);font-weight:600}
nav.bottom{display:none;position:fixed;bottom:0;left:0;right:0;background:var(--card);border-top:1px solid var(--line);padding:6px 0 calc(6px + env(safe-area-inset-bottom));z-index:6}
nav.bottom a{flex:1;padding:10px 0;font-size:13px;text-align:center}
nav.bottom a.on{color:var(--accent);font-weight:700}
main{max-width:1000px;margin:0 auto;padding:14px}
.banner{background:var(--warn-bg);color:var(--warn-ink);border-radius:10px;padding:8px 12px;font-size:13px;margin-bottom:12px}
.note{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font-size:13px;color:var(--mute);margin:10px 0}
.note b{color:var(--ink)}
.filters{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.filters a{font:inherit;font-size:13px;border:1px solid var(--line);background:var(--card);color:var(--ink);padding:6px 11px;border-radius:999px;cursor:pointer;text-decoration:none}
.filters a.on{background:var(--accent);border-color:var(--accent);color:#fff}
.filters .sp{flex:1}
.filters .viewtoggle{display:flex}
.pin{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute);margin:6px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}
.grid.compact{grid-template-columns:1fr;gap:0;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;display:flex;gap:12px;cursor:pointer;text-align:left;text-decoration:none;color:inherit}
.card:hover{border-color:var(--accent)}
.compact .card{border:0;border-bottom:1px solid var(--line);border-radius:0;padding:8px 12px;align-items:center}
.compact .card:last-child{border-bottom:0}
.compact .thumb{display:none}
.compact .chips.rev{display:none}
.thumb{flex:0 0 64px;height:64px;border-radius:8px;background:var(--chip);display:flex;align-items:center;justify-content:center;font-size:10px;color:var(--mute);text-align:center;padding:2px;overflow:hidden}
.thumb img{width:100%;height:100%;object-fit:cover;border-radius:8px}
.thumb.none{background:var(--chip)}
.cbody{flex:1;min-width:0}
.row1{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.sym{font-weight:700}
.side{font-size:12px;font-weight:600;padding:1px 7px;border-radius:6px;background:var(--chip);margin-left:6px;text-transform:uppercase}
.pnl{font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.pos{color:var(--win)}.neg{color:var(--loss)}.zero{color:var(--neutral)}
.sub{font-size:12px;color:var(--mute);margin-top:2px}
.chips{display:flex;gap:5px;flex-wrap:wrap;margin-top:6px}
.chip{font-size:11px;padding:2px 8px;border-radius:999px;background:var(--chip);color:var(--ink);white-space:nowrap}
.chip.st{border:1px solid var(--line);background:transparent}
.chip.ne{background:var(--warn-bg);color:var(--warn-ink)}
.chip.good{background:color-mix(in srgb,var(--ok) 18%,transparent);color:var(--ok)}
.chip.badc{background:color-mix(in srgb,var(--bad) 18%,transparent);color:var(--bad)}
.chip.muted{color:var(--mute)}
.empty{padding:28px 14px;text-align:center;color:var(--mute);background:var(--card);border:1px dashed var(--line);border-radius:12px}
h2{font-size:15px;margin:18px 0 8px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
.back{font:inherit;border:0;background:none;color:var(--accent);cursor:pointer;padding:4px 0;font-size:14px;text-decoration:none}
.dhead{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}
.dhead .big{font-size:28px;font-weight:800;font-variant-numeric:tabular-nums}
.dhead h2{font-size:20px;margin:0}
.picker{font:inherit;font-size:13px;padding:5px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);max-width:100%}
.pr{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:8px;margin-top:10px}
.pr div{background:var(--chip);border-radius:8px;padding:6px 10px;font-size:12px;color:var(--mute)}
.pr div b{display:block;font-size:15px;color:var(--ink);font-variant-numeric:tabular-nums}
.imgs{display:flex;gap:10px;overflow-x:auto;scroll-snap-type:x mandatory;padding-bottom:6px}
.img{flex:0 0 min(86%,360px);scroll-snap-align:start}
.img .ph{aspect-ratio:16/10;border-radius:10px;background:var(--chip);display:flex;align-items:center;justify-content:center;text-align:center;font-size:12px;color:var(--mute);padding:8px;overflow:hidden}
.img img{width:100%;height:100%;object-fit:contain;border-radius:10px}
.img .lab{font-size:13px;margin-top:6px}
.img .fn{font-size:11px;color:var(--mute);word-break:break-all}
dl.terms{display:grid;grid-template-columns:110px 1fr;gap:6px 12px;margin:0;font-size:14px}
dl.terms dt{color:var(--mute)}
dl.terms dd{margin:0}
.quote{border-left:3px solid var(--line);padding-left:10px;color:var(--ink);margin:8px 0 0;font-size:14px}
ol.tl{list-style:none;margin:0;padding:0 0 0 14px;border-left:2px solid var(--line)}
ol.tl li{position:relative;padding:0 0 12px 12px;font-size:14px}
ol.tl li::before{content:"";position:absolute;left:-21px;top:5px;width:10px;height:10px;border-radius:50%;background:var(--accent)}
ol.tl li.und::before{background:var(--mute)}
ol.tl .t{font-size:12px;color:var(--mute)}
.day{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute);margin:14px 0 6px}
.msg{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px;display:grid;grid-template-columns:auto 1fr;gap:4px 12px;align-items:center}
.exlab{background:var(--warn-bg);color:var(--warn-ink);font-size:11px;font-weight:700;padding:2px 8px;border-radius:6px;display:inline-block}
.pill{font-size:12px;padding:2px 9px;border-radius:999px;border:1px solid var(--line);display:inline-block;margin-right:6px}
.pill.sent{color:var(--ok);border-color:var(--ok)}
.pill.fail{color:var(--bad);border-color:var(--bad)}
.err{grid-column:1/-1;font-size:12px;color:var(--bad);font-family:ui-monospace,Menlo,monospace}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}
.sc{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
.sc h3{margin:0 0 2px;font-size:16px}
.sc .n{font-size:12px;color:var(--mute);margin-bottom:8px}
.sc.dim{opacity:.75}
.kv{display:grid;grid-template-columns:1fr auto;gap:3px 10px;font-size:14px}
.kv span:nth-child(odd){color:var(--mute)}
.kv span:nth-child(even){font-variant-numeric:tabular-nums;text-align:right}
.bar{display:flex;align-items:center;gap:8px;font-size:13px;margin:4px 0}
.bar .nm{width:150px;flex:0 0 150px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar .tr{flex:1;height:10px;background:var(--chip);border-radius:5px;position:relative}
.bar .fill{position:absolute;top:0;bottom:0;border-radius:5px}
.bar .v{width:64px;text-align:right;font-variant-numeric:tabular-nums}
table.rb{width:100%;border-collapse:collapse;font-size:14px}
table.rb td,table.rb th{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left}
table.rb th{font-size:12px;color:var(--mute);font-weight:600}
.mrow{background:var(--card);border:1px dashed var(--line);border-radius:12px;padding:10px 12px;margin-bottom:8px;cursor:pointer;text-decoration:none;color:inherit;display:block}
.mrow:hover{border-color:var(--accent)}
.mhead{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;font-size:15px}
.mlines{display:grid;gap:6px;margin-bottom:14px;font-size:13px}
.lk{display:inline-block;min-width:92px;color:#6b7280}
.msec{margin-bottom:14px}
.msec:last-child{margin-bottom:0}
.lk2{font-size:12px;font-weight:700;margin-bottom:6px;text-transform:uppercase;letter-spacing:.04em;color:#6b7280}
.dl{display:flex;align-items:center;gap:8px;margin-bottom:6px;font-size:13px;flex-wrap:wrap}
.dl .dn{min-width:92px}
.dl .pill{margin-right:0}
.dl .dt{color:#6b7280}
pre.mpre{font-size:13px;padding:10px}
.pill.pend{color:var(--warn-ink);background:var(--warn-bg);border-color:var(--warn-ink)}
.nul{color:var(--mute);font-family:ui-monospace,Menlo,monospace;font-size:12px}
pre.pub{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;margin:0;font:14px/1.5 ui-monospace,Menlo,monospace;white-space:pre-wrap;word-break:break-word}
.err2{color:var(--bad);font-family:ui-monospace,Menlo,monospace;font-size:12px}
@media (max-width:700px){
  nav.tabs{display:none}
  nav.bottom{display:flex}
  .filters .viewtoggle{display:none}
  .grid{grid-template-columns:1fr}
  .sync{margin-left:0;width:100%}
  dl.terms{grid-template-columns:90px 1fr}
  .bar .nm{width:100px;flex-basis:100px}
}
"""


def esc(s):
    return html.escape("" if s is None else str(s))


def pcls(n):
    return "pos" if n is not None and n > 0 else "neg" if n is not None and n < 0 else "zero"


def fmt_created(setup):
    """Created time as PT, e.g. Dec 2, 13:19 PT."""
    return lib.format_pt(setup.get("_created_dt"))


def trigger_term(setup, zone=None):
    """The Terms Trigger line, from the setup's entry type."""
    if setup.get("trigger"):
        # Authored wording stays, anchor pair appended so Terms
        # carry the same pair the monitor block shows.
        text = str(setup["trigger"])
        cfg = setup.get("line") or setup.get("line_limit")
        pair = lib.anchor_pair_text(
            cfg, setup.get("line_timeframe")
            or setup.get("timeframe") or "", zone) if cfg else None
        return "%s (%s)" % (text, pair) if pair else text
    direction = (setup.get("direction") or "").lower()
    if setup.get("line"):
        line = setup["line"]
        tf = setup.get("line_timeframe") or setup.get("timeframe") or ""
        word = "below" if direction == "short" else "above"
        a1 = line.get("anchor1") or {}
        a2 = line.get("anchor2") or {}
        p1, p2 = a1.get("price"), a2.get("price")
        desc = "%s close %s the line" % (tf, word) if tf else "close %s the line" % word
        if p1 is not None and p2 is not None:
            rising = "rising" if float(p2) > float(p1) else "falling"
            kind = line.get("kind") or "line"
            scale = line.get("scale")
            desc += " (%s %s" % (rising, kind)
            if scale:
                desc += ", %s scale" % scale
            desc += ": %s to %s)" % (lib.format_price(p1), lib.format_price(p2))
        pair = lib.anchor_pair_text(line, tf, zone)
        if pair:
            desc += " (%s)" % pair
        return desc
    if setup.get("line_limit"):
        line = setup["line_limit"]
        tf = setup.get("line_timeframe") or setup.get("timeframe") or ""
        desc = "%s limit on the line" % tf if tf else "limit on the line"
        pair = lib.anchor_pair_text(line, tf, zone)
        if pair:
            desc += " (%s)" % pair
        return desc
    if setup.get("trigger_price") is not None:
        tf = setup.get("timeframe") or ""
        word = "over" if direction == "long" else "below"
        return "%s close %s %s" % (tf, word, lib.format_price(setup["trigger_price"])) if tf \
            else "close %s %s" % (word, lib.format_price(setup["trigger_price"]))
    if setup.get("limit_price") is not None:
        return "Limit fill at %s" % lib.format_price(setup["limit_price"])
    return "Market entry on the user's word, %s" % fmt_created(setup)


def terms_for(setup, defaults=None, defaults_mtime=None, zone=None):
    """Terms rows for the trade detail: From (AI setups only),
    Trigger, Target, Exit, Stop, Size, Leverage, Note."""
    lev = lib.effective_leverage(setup, defaults, defaults_mtime)
    mm = setup.get("margin_mode")
    if lev is not None:
        lev_s = "%sx" % lib.format_price(lev)
        if mm:
            lev_s += ", %s" % mm
    else:
        lev_s = "unknown"
    size = setup.get("size")
    unit = setup.get("size_unit") or setup.get("_base") or ""
    size_s = "%s %s" % (lib.format_price(size), unit) if size is not None else "none"
    stop = setup.get("stop")
    stop_s = "none" if stop is None or stop == "none" else lib.format_price(stop)
    target = setup.get("target")
    rows = []
    # Origin (Dec 18, 2026): only a suggested (AI) setup shows
    # where it came from; user setups (absent/user) show nothing.
    if setup.get("origin") == "ai":
        rows.append(("From", "AI"))
    return rows + [
        ("Trigger", trigger_term(setup, zone)),
        ("Target", lib.format_price(target) if target is not None else "none"),
        ("Exit", lib.exit_description(setup, include_anchors=True, zone=zone) or "none"),
        ("Stop", stop_s),
        ("Size", size_s),
        ("Leverage", lev_s),
        ("Note", setup.get("note") or "none"),
    ]


def events_for(setup):
    """Timeline events built from the setup file's recorded fields.
    Entry fill times are not recorded, so the entry event says so."""
    events = []
    created = fmt_created(setup)
    direction = (setup.get("direction") or "").lower()
    events.append({"t": created, "e": "Created. %s" % trigger_term(setup),
                   "und": False})
    if setup.get("entry_price") is not None:
        events.append({"t": "Entry fill, time not recorded",
                       "e": "%s filled at %s." % (
                           direction.capitalize(),
                           lib.format_price(setup.get("entry_price"))),
                       "und": True})
    if setup.get("closed_at"):
        reason = setup.get("close_reason") or setup.get("status") or "closed"
        pnl = setup.get("realized_pnl")
        e = "%s." % reason
        if pnl is not None:
            e += " Realized %s." % lib.money(pnl)
        events.append({"t": lib.format_pt(setup.get("_closed_dt")),
                       "e": e, "und": False})
    elif lib.never_entered(setup) and setup.get("status") in lib.NEVER_ENTERED_STATUSES:
        events.append({"t": "Expiry time not recorded",
                       "e": "Status %s. Never entered." % setup.get("status"),
                       "und": True})
    for im in setup.get("_images") or []:
        added = lib.parse_iso(im.get("added_at"))
        events.append({"t": lib.format_pt(added) if added else "time not recorded",
                       "e": "%s image added." % (im.get("role") or "Image").capitalize(),
                       "und": False})
    return events


def chips_for(t):
    h = '<span class="chip st">%s</span>' % esc(t.get("status") or "")
    if lib.never_entered(t):
        h += '<span class="chip ne">Never entered</span>'
    cat = t.get("category")
    h += '<span class="chip %s">category: %s</span>' % (
        "" if cat else "muted", esc(cat or "none"))
    # Origin (Dec 18, 2026): "From: AI" chip only on a suggested
    # setup; user setups carry no origin chip.
    if t.get("origin") == "ai":
        h += '<span class="chip">From: AI</span>'
    return h


def review_chips(t):
    r = t.get("review")
    if not r:
        return '<span class="chip muted">review: none</span>'
    d, e = r.get("direction"), r.get("exit")
    out = ""
    if d:
        out += '<span class="chip %s">direction %s</span>' % (
            "good" if d == "right" else "badc", esc(d))
    if e:
        out += '<span class="chip %s">exit %s</span>' % (
            "good" if e == "right" else "badc", esc(e))
    return out or '<span class="chip muted">review: none</span>'


def page(title, active, sync_html, body):
    """Full HTML page: header with tabs + sync time, body, bottom nav."""
    tabs = "".join(
        '<a href="/%s" class="%s">%s</a>' % (v, "on" if active == v else "", label)
        for v, label in (("trades", "Trades"), ("messages", "Messages"),
                         ("stats", "Stats")))
    return ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, "
            "viewport-fit=cover\"><title>%s</title><style>%s</style></head><body>"
            "<header class=\"top\"><h1>Trading journal</h1>"
            "<nav class=\"tabs\" id=\"toptabs\">%s</nav>"
            "<div class=\"sync\">%s &middot; Bitunix only &middot; read-only</div>"
            "</header><main id=\"app\">%s</main>"
            "<nav class=\"bottom\" id=\"bottomtabs\">%s</nav></body></html>") % (
                esc(title), CSS, tabs, sync_html, body, tabs)


def sync_html(synced, stale_minutes=35):
    """Header sync line. Warns (highlighted) when the sync is older than
    the monitor interval."""
    if not synced or not synced.get("synced_at"):
        return "Synced at: <b>no sync yet</b>"
    dt = lib.parse_iso(synced["synced_at"])
    if dt is None:
        return "Synced at: <b>no sync yet</b>"
    now = lib.pt_now()
    age_min = (now - dt).total_seconds() / 60.0
    label = lib.format_pt(dt)
    if age_min > stale_minutes:
        return "Synced at: <b>%s (stale, %.0f min ago)</b>" % (label, age_min)
    return "Synced at: %s" % label

# ---- Views (server-side equivalents of the mockup's view functions) ----

FILTERS = (("all", "All"), ("thesis", "Thesis"), ("reps", "Reps"),
           ("open", "Open"), ("closed", "Closed"), ("never", "Never entered"))


def _is_open(t):
    return lib.is_open_setup(t)


def _filter_trades(trades, filt):
    if filt == "thesis" or filt == "reps":
        return [t for t in trades if t.get("category") == filt]
    if filt == "open":
        return [t for t in trades if _is_open(t)]
    if filt == "closed":
        return [t for t in trades if not _is_open(t) and not lib.never_entered(t)]
    if filt == "never":
        return [t for t in trades if lib.never_entered(t)]
    return list(trades)


def _card(t):
    images = t.get("_images") or []
    if images:
        first = images[0]
        th = ('<div class="thumb"><img src="/images/%s" alt="%s"></div>'
              % (esc(first.get("file")), esc(first.get("role") or "image")))
    else:
        th = '<div class="thumb none">no image</div>'
    pnl = t.get("realized_pnl")
    if pnl is None:
        pnl_h = '<span class="pnl zero">Never entered</span>'
    else:
        pnl_h = '<span class="pnl %s">%s</span>' % (pcls(pnl), lib.money(pnl))
    if lib.never_entered(t):
        px = "Trigger %s &middot; no fills" % esc(trigger_term(t))
    else:
        px = "Entry %s &rarr; Exit %s" % (
            lib.format_price(t.get("entry_price")),
            lib.format_price(t.get("close_price")))
    return ('<a class="card" href="/trade/%s">%s'
            '<div class="cbody"><div class="row1"><div>'
            '<span class="sym">%s</span><span class="side">%s</span></div>%s</div>'
            '<div class="sub">%s &middot; created %s</div>'
            '<div class="chips">%s</div>'
            '<div class="chips rev">%s</div></div></a>') % (
                esc(t["id"]), th, esc(t.get("_base") or t.get("symbol") or ""),
                esc(t.get("direction") or ""), pnl_h, px, fmt_created(t),
                chips_for(t), review_chips(t))


def view_trades(all_trades, filt="all", compact=False, hidden_count=0):
    """Trades tab: open trades pinned, then newest first. Test trades are
    hidden; the note says how many."""
    filt = filt if filt in dict(FILTERS) else "all"
    shown = [t for t in all_trades if not t.get("_is_test")]
    lst = _filter_trades(shown, filt)
    q = ("?filter=%s" % filt) if filt != "all" else ""
    h = '<div class="filters">'
    for f, label in FILTERS:
        href = "/trades" if f == "all" else "/trades?filter=%s" % f
        h += '<a href="%s" class="%s">%s</a>' % (href, "on" if filt == f else "", label)
    h += ('<span class="sp"></span><span class="viewtoggle">'
          '<a href="/trades%s" class="%s">Cards</a>'
          '<a href="/trades?view=compact%s" class="%s">Compact list</a></span></div>') % (
              q, "" if compact else "on",
              ("&filter=" + filt) if filt != "all" else "",
              "on" if compact else "")
    open_list = [t for t in lst if _is_open(t)]
    h += '<div class="pin">Open trades (pinned)</div>'
    if open_list:
        h += '<div class="grid">' + "".join(_card(t) for t in open_list) + '</div>'
    else:
        h += '<div class="sub" style="margin-bottom:10px">No open trades right now.</div>'
    rest = [t for t in lst if not _is_open(t)]
    h += '<div class="pin">Newest first</div>'
    if rest:
        h += ('<div class="grid%s">' % (" compact" if compact else "")
              + "".join(_card(t) for t in rest) + '</div>')
    else:
        if filt in ("thesis", "reps"):
            msg = ('No trades categorized "%s" yet. No setup file has a '
                   'category today.' % filt)
        else:
            msg = "Nothing matches this filter."
        h += '<div class="empty">%s</div>' % msg
    h += ('<div class="note"><b>Test trades are hidden.</b> Rule: margin is '
          'size x entry price / leverage. A trade with margin under $%.0f is a '
          'test trade and is hidden from Trades and not counted in Stats; '
          'trades at or around $20 margin are shown. Result today: %d test '
          'setup(s) hidden, %d shown. Tests stay uncategorized.</div>') % (
              lib.TEST_MARGIN_THRESHOLD_USD, hidden_count, len(shown))
    return h


def view_detail(t, all_trades, defaults=None, defaults_mtime=None, zone=None):
    """Trade detail page: outcome header, images, review, terms, events."""
    pnl = t.get("realized_pnl")
    h = '<a class="back" href="/trades">&larr; Trades</a> '
    h += '<select class="picker" onchange="location=this.value">'
    for x in all_trades:
        h += '<option value="/trade/%s"%s>%s %s (%s)</option>' % (
            esc(x["id"]), " selected" if x["id"] == t["id"] else "",
            esc(x.get("_base") or x.get("symbol") or ""), esc(x.get("direction") or ""),
            esc(x["id"]))
    h += '</select>'
    h += ('<div class="panel" style="margin-top:10px"><div class="dhead"><div>'
          '<h2>%s %s</h2><div class="sub">%s &middot; created %s</div></div>') % (
              esc(t.get("_base") or t.get("symbol") or ""),
              esc(t.get("direction") or ""), esc(t["id"]), fmt_created(t))
    if pnl is None:
        h += '<div class="big zero" style="font-size:22px">Never entered</div>'
    else:
        h += ('<div class="big %s">%s<span class="sub"> USDT</span></div>'
              % (pcls(pnl), lib.money(pnl)))
    h += '</div><div class="chips">%s%s' % (chips_for(t), review_chips(t))
    if t.get("_outcome"):
        h += '<span class="chip">%s</span>' % t["_outcome"]
    h += '</div>'
    if t.get("entry_price") is not None:
        h += ('<div class="pr"><div>Entry price<b>%s</b></div>'
              '<div>Exit price<b>%s</b></div>'
              '<div>Realized P&amp;L<b class="%s">%s</b></div></div>') % (
                  lib.format_price(t.get("entry_price")),
                  lib.format_price(t.get("close_price")),
                  pcls(pnl), lib.money(pnl))
    else:
        h += ('<div class="pr"><div>Status<b>%s</b></div>'
              '<div>Entry price<b>none</b></div>'
              '<div>Exit price<b>none</b></div></div>') % esc(t.get("status") or "")
    h += '</div>'

    h += '<h2>Images</h2>'
    images = t.get("_images") or []
    if images:
        h += '<div class="imgs">'
        for im in images:
            h += ('<div class="img"><div class="ph"><img src="/images/%s" '
                  'alt="%s"></div><div class="lab"><span class="chip">%s</span> %s</div>'
                  '<div class="fn">%s</div></div>') % (
                      esc(im.get("file")), esc(im.get("label") or ""),
                      esc(im.get("role") or ""), esc(im.get("label") or ""),
                      esc(im.get("file")))
        h += '</div>'
    else:
        h += '<div class="empty">No images for this setup.</div>'

    h += '<h2>Review</h2><div class="panel">'
    r = t.get("review")
    if r:
        h += '<div class="chips" style="margin-top:0">%s</div>' % review_chips(t)
        if r.get("note"):
            h += '<p class="quote">%s</p>' % esc(r["note"])
    else:
        h += '<span class="sub">No review yet.</span>'
    h += '</div>'

    h += '<h2>Terms</h2><div class="panel"><dl class="terms">'
    for k, v in terms_for(t, defaults, defaults_mtime, zone):
        h += '<dt>%s</dt><dd>%s</dd>' % (esc(k), esc(v))
    h += '</dl></div>'

    h += '<h2>Events</h2><div class="panel"><ol class="tl">'
    for ev in events_for(t):
        h += '<li%s><div class="t">%s</div>%s</li>' % (
            ' class="und"' if ev.get("und") else "", esc(ev["t"]), esc(ev["e"]))
    h += '</ol></div>'
    return h


def _delivery_lines(deliveries):
    out = ""
    for d in deliveries:
        nm = (d.get("channel") or "").capitalize()
        st = d.get("status")
        pill = "sent" if st == "sent" else "fail" if st == "failed" else "pend"
        sent = d.get("sent_at")
        sent_s = lib.format_pt(lib.parse_iso(sent)) if sent else "not sent yet"
        out += ('<div class="dl"><span class="dn">%s</span>'
                '<span class="pill %s">%s</span>'
                '<span class="dt">%s</span></div>') % (esc(nm), pill, esc(st), sent_s)
        if d.get("error"):
            out += ('<div class="dl derr"><span class="dn"></span>'
                    '<span class="err2">error: %s</span></div>') % esc(d["error"])
    return out


def _msg_head(m):
    kind = m.get("kind")
    if kind == "entry":
        head = "LIVE"
    elif kind == "exit":
        head = "EXIT"
    else:
        head = "DIGEST"
    if kind == "digest":
        n = count_digest_holdings(m.get("body") or "")
        tail = "%d holding%s" % (n, "" if n == 1 else "s") if n else "holdings"
        return "%s &middot; %s" % (head, tail)
    ticker = m.get("ticker") or ""
    direction = m.get("direction") or ""
    return "%s &middot; %s %s" % (head, esc(ticker), esc(direction))


def view_messages(messages):
    """Messages tab: ONLY the message log. No schema, no templates."""
    if not messages:
        return ('<div class="empty">No messages yet. The outbox is empty: '
                'no entry or exit has been published since the watcher '
                'started, and no 8pm digest has run with positions open.</div>'
                '<div class="note">Retry is done by telling Muse in chat; '
                'there is no Retry button and nothing is editable here.</div>')
    # Group by PT day, newest first.
    days = {}
    order = []
    for m in messages:
        dt = lib.parse_iso(m.get("created_at"))
        day = lib.format_pt(dt).rsplit(", ", 1)[0] if dt else "Unknown"
        if day not in days:
            days[day] = []
            order.append(day)
        days[day].append(m)
    h = ""
    for day in order:
        h += '<div class="day">%s</div>' % esc(day)
        for m in days[day]:
            h += ('<a class="mrow" href="/message/%d">'
                  '<div class="mhead"><b>%s</b></div>'
                  '<div class="mlines">'
                  '<div><span class="lk">Reason</span>%s</div>') % (
                      m["id"], _msg_head(m), esc(m.get("reason") or ""))
            if m.get("kind") == "exit" and m.get("realized_pnl") is not None:
                pnl = m["realized_pnl"]
                # Mockup format for the log Realized line: -$31.11 / +$67.81.
                realized = "%s$%.2f" % (
                    "+" if pnl > 0 else "-" if pnl < 0 else "", abs(pnl))
                h += ('<div><span class="lk">Realized</span><b class="%s">%s</b></div>'
                      % (pcls(pnl), realized))
            h += ('<div><span class="lk">Time</span>%s</div>'
                  '<div><span class="lk">Setup</span>%s</div>'
                  '<div><span class="lk">Message id</span>#%d</div></div>'
                  '<div class="msec"><div class="lk2">Delivery</div>%s</div>'
                  '<div class="msec"><div class="lk2">Published text</div>'
                  '<pre class="pub mpre">%s</pre></div></a>') % (
                      lib.format_pt(lib.parse_iso(m.get("created_at"))),
                      esc(m.get("setup_id")) if m.get("setup_id") else
                      '<span class="nul">NULL</span> (digest)',
                      m["id"], _delivery_lines(m.get("deliveries") or []),
                      esc(m.get("body") or ""))
    h += ('<div class="note">Tap a row for the full record, the exact published '
          'text and the per-channel delivery. The journal shows message text '
          'as stored and never reformats it.</div>')
    return h


def view_msg_detail(m):
    """Message detail: published text and per-channel delivery only."""
    h = ('<a class="back" href="/messages">&larr; Messages</a>'
         '<div class="panel" style="margin-top:10px"><div class="dhead"><div>'
         '<h2>Message #%d &middot; %s</h2><div class="sub">created_at %s</div>'
         '</div></div></div>') % (
             m["id"], esc(m.get("kind") or ""),
             lib.format_pt(lib.parse_iso(m.get("created_at"))))
    h += '<h2>Published text (body)</h2><pre class="pub">%s</pre>' % esc(m.get("body") or "")
    h += ('<div class="note"><b>Decided:</b> position size and realized P&amp;L '
          'do not go out in published messages. The text carries the outcome, '
          'instrument, reason, entry and close prices and venue only. The '
          'journal still stores size and realized_pnl for its own use.</div>')
    h += ('<div class="note">Plain text, no markup, so it reads the same on '
          'Telegram and Discord. Blank lines between sections and a headline '
          'block come from the monitor report; it is shorter and has no state '
          'lines, Bar line, current price or setup ids.</div>')
    h += '<h2>Delivery</h2><div class="panel"><table class="rb">'
    h += '<tr><th>channel</th><th>status</th><th>sent_at</th><th>error</th></tr>'
    for d in m.get("deliveries") or []:
        sent = d.get("sent_at")
        h += '<tr><td>%s</td><td>%s</td><td>%s</td><td class="%s">%s</td></tr>' % (
            esc(d.get("channel") or ""), esc(d.get("status") or ""),
            lib.format_pt(lib.parse_iso(sent)) if sent else
            '<span class="nul">NULL</span>',
            "err2" if d.get("error") else "",
            esc(d.get("error") or ""))
    h += ('</table><div class="sub" style="margin-top:6px">A failed channel is '
          'read-only; retry is from chat.</div></div>')
    if m.get("kind") == "digest":
        h += ('<div class="note"><b>Digest rule:</b> sent at 8:00 PM PT only '
              'when at least one position is holding, and it lists holding '
              'positions only. It is not the monitor heartbeat. No current '
              'price or unrealized P&amp;L is shown: the setup files do not '
              'record one.</div>')
    return h


def view_stats(trades):
    """Stats tab: category cards, review breakdown, P&L by trade.

    Win/loss/scratch counts are price-based (entry vs exit, scratch
    within +/-0.10%; see journal/lib.py outcome). Total/average P&L
    remain net realized, over the classified trades that record it.
    """
    shown = [t for t in trades if not t.get("_is_test")]
    done = [t for t in shown if t.get("_outcome") is not None]
    hidden_n = len(trades) - len(shown)

    def card(name, setups, classified, dim=False):
        w = sum(1 for t in classified if t["_outcome"] == "win")
        l = sum(1 for t in classified if t["_outcome"] == "loss")
        s = sum(1 for t in classified if t["_outcome"] == "scratch")
        n = len(classified)
        pnls = [t["realized_pnl"] for t in classified
                if t.get("realized_pnl") is not None]
        tot = sum(pnls)
        avg = tot / len(pnls) if pnls else 0
        wr = ("%d%% (%d of %d)" % (round(w / n * 100), w, n)) if n else "no data (0 of 0)"
        return ('<div class="sc%s"><h3>%s</h3>'
                '<div class="n">n = %d classified trades (%d setups)</div>'
                '<div class="kv"><span>Trades</span><span>%d</span>'
                '<span>Wins</span><span>%d</span><span>Losses</span><span>%d</span>'
                '<span>Scratches</span><span>%d</span>'
                '<span>Win rate</span><span>%s</span>'
                '<span>Total P&amp;L</span><span class="%s">%s</span>'
                '<span>Average P&amp;L</span><span class="%s">%s</span></div></div>') % (
                    " dim" if dim else "", esc(name), n, setups, n, w, l, s, wr,
                    pcls(tot) if pnls else "",
                    lib.money(tot) if pnls else "--",
                    pcls(avg) if pnls else "",
                    lib.money(avg) if pnls else "--")

    def cat_trades(cat):
        return [t for t in done if (t.get("category") or None) == cat]

    h = ('<div class="note" style="margin-top:0">Small samples: n is shown on '
         'every card and is not enough to read a pattern. Test trades (%d hidden '
         'setups) are excluded. Trades with no price outcome (%d: never '
         'entered, still open, or missing entry/close prices) are '
         'excluded from win rate.</div>') % (
             hidden_n, len(shown) - len(done))
    h += '<div class="cards">'
    h += card("Thesis", len([t for t in shown if t.get("category") == "thesis"]),
              cat_trades("thesis"), dim=True)
    h += card("Reps", len([t for t in shown if t.get("category") == "reps"]),
              cat_trades("reps"), dim=True)
    h += card("Uncategorized", len([t for t in shown if not t.get("category")]),
              cat_trades(None))
    h += '</div>'
    h += ('<div class="note"><b>Outcome rule:</b> price-based, entry vs '
          'exit. Win = direction-adjusted price move above +0.10%, loss = '
          'below -0.10%, scratch = within &plusmn;0.10%. Fees and net '
          'realized P&amp;L never decide the outcome; total and average '
          'P&amp;L above are the monitor\'s recorded net realized P&amp;L '
          'as-is.</div>')

    reviewed = [t for t in shown if t.get("review")]
    dir_right = sum(1 for t in reviewed if t["review"].get("direction") == "right")
    dir_wrong = sum(1 for t in reviewed if t["review"].get("direction") == "wrong")
    ex_tight = sum(1 for t in reviewed if t["review"].get("exit") == "too_tight")
    ex_right = sum(1 for t in reviewed if t["review"].get("exit") == "right")
    ex_wide = sum(1 for t in reviewed if t["review"].get("exit") == "too_wide")
    not_rev = len(shown) - len(reviewed)
    h += '<h2>Review breakdown</h2><div class="cards">'
    h += ('<div class="sc"><h3>Direction</h3><div class="n">n = %d reviewed trades '
          '(of %d shown setups)</div><div class="kv"><span>Right</span><span>%d</span>'
          '<span>Wrong</span><span>%d</span><span>Not reviewed</span><span>%d</span>'
          '</div></div>') % (len(reviewed), len(shown), dir_right, dir_wrong, not_rev)
    h += ('<div class="sc"><h3>Exit</h3><div class="n">n = %d reviewed trades</div>'
          '<div class="kv"><span>Too tight</span><span>%d</span><span>Right</span>'
          '<span>%d</span><span>Too wide</span><span>%d</span>'
          '<span>Not reviewed</span><span>%d</span></div></div>') % (
              len(reviewed), ex_tight, ex_right, ex_wide, not_rev)
    h += '</div>'
    reviewed_ids = ", ".join(t["id"] for t in reviewed) or "none yet"
    note = 'Reviews exist only for %s.' % reviewed_ids
    xag = [t for t in reviewed if t["id"] == "xag-short-20261202"]
    if xag:
        note += (' Direction can be right and the trade still lose money (see '
                 'XAG: direction wrong, exit right, -31.11).')
    h += '<div class="note">%s</div>' % esc(note)

    if done:
        mx = max(abs(t["realized_pnl"]) for t in done) or 1
        tot = sum(t["realized_pnl"] for t in done)
        h += '<h2>P&amp;L by trade</h2><div class="panel">'
        for t in done:
            pnl = t["realized_pnl"]
            w = round(abs(pnl) / mx * 50)
            style = ("left:50%%;width:%d%%;background:var(--win)" % w) if pnl >= 0 \
                else ("left:%d%%;width:%d%%;background:var(--loss)" % (50 - w, w))
            created = fmt_created(t).split(",")[0]
            h += ('<div class="bar"><span class="nm">%s %s %s</span>'
                  '<span class="tr"><span class="fill" style="%s"></span></span>'
                  '<span class="v %s">%s</span></div>') % (
                      esc(t.get("_base") or ""), esc(t.get("direction") or ""),
                      esc(created), style, pcls(pnl), lib.money(pnl))
        h += ('<div class="sub" style="margin-top:6px">Total %s across n = %d. '
              'Setups that never entered have no bar.</div></div>') % (
                  lib.money(tot), len(done))
    else:
        h += '<h2>P&amp;L by trade</h2><div class="empty">No realized P&amp;L yet.</div>'
    return h
