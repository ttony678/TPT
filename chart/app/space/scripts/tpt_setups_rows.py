#!/usr/bin/env python3
"""Print the importTptSetups payload for the Chart Space.

Bridge (Dec 20 2026): the Space privileged host fs is not the VM
fs, so neither $TPT_HOME/setups nor the TPT repo exists on the
host and the Manage pane broke after the TPT_HOME
cutover/repoint ("setup files not found"). This VM-side script
reads the real top-level setup files (bitunix/ibkr, completed/
never included), formats rows with TPT's own journal helpers
(trigger_term, exit_description, format_price) exactly as the
host reader in server/src/privileged.ts does, and prints
{"setups": [...], "unreadable": n, "generated_at": iso,
"source_hash": sha256, "trigger": name} for the agent to pass
verbatim to the chart Space action importTptSetups. The
freshness metadata (lib/setup_mirror.py, ADR-0028) hashes the
exact raw bytes formatted here, so the Manage pane can label
the mirror STALE instead of silently aging, and the agent can
verify the imported hash matches the monitor/CLI announcement.
Pass --trigger monitor|create|edit|close|manual|auto naming
what asked for the refresh (default manual). The mirror is
display-only; setup files stay truth and are never edited
here. Keep the formatter below in step with TPT_SCRIPT in
privileged.ts (same rows either path).
"""
import glob
import json
import os
import sys

TPT = os.path.expanduser(os.environ.get("TPT_DIR") or "{{TPT_DIR}}")


def setups_root():
    home = (os.environ.get("TPT_HOME") or "").strip()
    candidates = []
    if home:
        candidates.append(os.path.expanduser(home))
    candidates.append(os.path.expanduser("{{TPT_HOME}}"))
    candidates.append(os.path.expanduser("~/tpt_user_files"))
    for cand in candidates:
        root = os.path.join(cand, "setups")
        if os.path.isdir(root):
            return root
    raise SystemExit(
        "setup files not found under any of: "
        + ", ".join(os.path.join(c, "setups") for c in candidates)
    )


trigger = "manual"
args = sys.argv[1:]
if args[:1] == ["--trigger"] and len(args) == 2 and args[1]:
    trigger = args[1]
elif args:
    raise SystemExit(
        "usage: tpt_setups_rows.py [--trigger NAME]")

root = setups_root()
os.environ["TPT_HOME"] = os.path.dirname(root)
# Entries carry raw bytes: the source hash covers exactly the
# bytes formatted below (no newline translation, no re-read).
entries = []
for venue in ("bitunix", "ibkr"):
    for path in sorted(glob.glob(os.path.join(root, venue, "*.json"))):
        try:
            with open(path, "rb") as fh:
                entries.append((venue, os.path.basename(path), fh.read()))
        except Exception:
            entries.append((venue, os.path.basename(path), None))

sys.path.insert(0, os.path.join(TPT, "lib"))
sys.path.insert(0, TPT)
from journal import lib
from journal.render import trigger_term
from setup import parse_max_wait, parse_iso
import setup_mirror
import setup_overlay

TERMINAL = {'closed_past_target', 'closed_exit', 'closed_tp',
            'closed_other', 'closed_manual', 'trigger_failed',
            'expired', 'discarded'}

def text(v):
    return v if isinstance(v, str) and v else None

def num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)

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
        # Automatic chart overlay geometry (entry/TP/SL/exit,
        # live vs watching; no size/P&L by construction).
        'overlay': setup_overlay.overlay_for_setup(s),
    })

payload = {"setups": rows, "unreadable": unreadable}
payload.update(setup_mirror.payload_metadata(
    trigger, entries=entries))
json.dump(payload, sys.stdout)
sys.stdout.write("\n")
