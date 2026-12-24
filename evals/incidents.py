"""Incident registry for the incident/revert eval (ADR-0021).

Each incident is a real production bug or audit finding whose fix
shipped. The revert is a minimal inverse change: exact string
replacements (file, fixed_snippet, buggy_snippet) applied to a temp
copy of the repo by run_incident_eval.py. The eval then runs the
expected test file(s); the incident is "caught" when those tests
fail with the bug reintroduced, "escaped" when they pass.

Process rule: every production bug fix adds an incident entry here
in the same PR. A snippet that no longer matches exactly once is a
stale patch: the runner and the suite both fail loudly naming the
incident, because a stale revert silently measuring nothing is
worse than no eval.

Candidates considered and dropped for now:
- Percent tag (PR #41): feature addition, not a bug; reverting it
  measures feature tests, not incident regression.
- Mtime fill seeding guards (PR #39): the numeric-string timestamp
  incident below covers the parsing half; the seeding guards have
  no single-snippet revert that reproduces the original absence.

Retired by ADR-0038 (a partial fill is the whole trade), which removed
the code each one broke:
- partial-read-as-full-entry: a partial with no order left never got its
  remainder placed; no remainder is placed any more.
- partial-exit-stale-quantity: a separate partial exit closed the
  quantity read before its cancel; that exit is gone. The cancel race
  itself is partial-fill-under-cancel-uncounted below.
- remainder-quantity-float-noise: size - filled went out unrounded; no
  order is sized from a remainder any more.
"""

INCIDENTS = [
    {
        "id": "partial-fill-repair-blindness",
        "date": "2026-12-13",
        "fix": "PR #45 (f907575)",
        "description": "old_order_state read a visible partial-fill "
                       "position as fully filled, so replace_entry "
                       "repair abandoned the resting remainder under "
                       "old TP/SL and edited levels never reached "
                       "the venue.",
        "revert": [(
            "lib/placement.py",
            '        if position is not None:\n'
            '            _require_partial_quantity(setup, oid, detail, position)\n'
            '    return "live"',
            '        if position is not None:\n'
            '            return "filled"\n'
            '    return "live"',
        )],
        "tests": ["execution/tests/test_partial_replace_repair.py"],
    },
    {
        "id": "orderlist-parser-shape",
        "date": "2026-12-13",
        "fix": "PR #36 (93cf36c)",
        "description": "order_by_client_id guessed the pending-orders "
                       "response shape; live venue rows sit under "
                       "data.orderList with data.total as a string "
                       "(LTC live test step 2).",
        "revert": [(
            "lib/broker.py",
            '        rows = data.get("orderList") if isinstance(data, dict) else None',
            '        rows = data.get("list") if isinstance(data, dict) else None',
        )],
        "tests": ["execution/tests/test_orderlist_parser.py"],
    },
    {
        "id": "duplicate-clientid-query-before-retry",
        "date": "2026-12-13",
        "fix": "PR #37 (d0477fb)",
        "description": "Venue does not deduplicate clientId post-fill "
                       "(LTC step 3 created a real second order), so "
                       "re-placing requires definitive not-found; a "
                       "query failure must wedge, never re-place blind.",
        "revert": [(
            "lib/placement.py",
            "    except RuntimeError as e:\n"
            "        raise SetupError(\n"
            "            \"could not reconcile placement intent %s: %s; not \"\n"
            "            \"placing (NEEDS AGENT)\"\n"
            "            % (intent[\"client_id\"], str(e)[:200]))",
            "    except RuntimeError as e:\n"
            "        return None",
        )],
        "tests": ["execution/tests/test_query_before_retry.py"],
    },
    {
        "id": "numeric-string-timestamp",
        "date": "2026-12-13",
        "fix": "PR #39 (46c22b9)",
        "description": "Bitunix sends ctime/mtime as millisecond "
                       "strings; the parser only accepted numbers, so "
                       "venue fill times never parsed.",
        "revert": [(
            "lib/placement.py",
            "    if isinstance(value, str) and value.strip().isdigit():\n"
            "        value = int(value.strip())",
            "    if isinstance(value, str) and False:\n"
            "        value = int(value.strip())",
        )],
        "tests": ["execution/tests/test_mtime_fill_seeding.py"],
    },
    {
        "id": "hedge-leg-tpsl-scoping",
        "date": "2026-12-12",
        "fix": "Audit Batch A, PR #26 (7360a44)",
        "description": "TP/SL cancel was symbol-wide; exiting one "
                       "hedge leg stripped the opposite leg's TP/stop "
                       "and left it naked. Cancel is scoped by "
                       "positionId.",
        "revert": [(
            "lib/broker.py",
            "            row_pid = o.get(\"positionId\")\n"
            "            if row_pid is None or str(row_pid) != str(pid):\n"
            "                continue",
            "            row_pid = o.get(\"positionId\")\n"
            "            if False:\n"
            "                continue",
        )],
        "tests": ["execution/tests/test_broker.py"],
    },
    {
        "id": "cap-counts-resting-orders",
        "date": "2026-12-12",
        "fix": "Audit Batch C, PR #28 (377584a)",
        "description": "Position cap counted only in-trade setups; a "
                       "resting order fills without further guard, so "
                       "it must hold its cap slot from placement.",
        "revert": [(
            "lib/placement.py",
            '    if setup.get("order_id") or setup.get("position_id"):',
            '    if setup.get("position_id"):',
        )],
        "tests": ["execution/tests/test_batch_c.py"],
    },
    {
        "id": "above-1h-trigger-refusal",
        "date": "2026-12-12",
        "fix": "Audit Batch G, PR #33 (20b2f26); ADR-0005; enforcement moved to SUPPORTED_TIMEFRAMES Dec 16, 2026",
        "description": "Above-1h close triggers are Bitunix-only; "
                       "enforcement lived in the creation flow only, "
                       "so a hand-written IBKR 4h trigger could trade "
                       "on an unaligned grid. Refused at validation.",
        "revert": [(
            "lib/setup.py",
            '        if supported is not None \\\n'
            '                and timeframe.lower() not in supported:',
            '        if supported is not None \\\n'
            '                and timeframe.lower() in ():',
        )],
        "tests": ["execution/tests/test_batch_g.py"],
    },
    {
        "id": "price-based-outcome-classification",
        "date": "2026-12-13",
        "fix": "PR #42 (76c6c85); ADR-0018",
        "description": "W/L/S was classified on net realized P&L; "
                       "Tony's rule is price-based (entry vs exit, "
                       "scratch within +/-0.10%) regardless of fees. "
                       "Revert widens the scratch band so real wins "
                       "and losses read as scratches, the observable "
                       "misclassification.",
        "revert": [(
            "journal/lib.py",
            'SCRATCH_BAND_PCT = Decimal("0.10")',
            'SCRATCH_BAND_PCT = Decimal("999")',
        )],
        "tests": ["journal/tests/test_lib.py",
                  "execution/tests/test_outcome_tag.py"],
    },
    {
        "id": "intrade-stop-vs-entry",
        "date": "2026-12-15",
        "fix": "Dec 15, 2026 in-trade stop validation fix",
        "description": "In-trade stop edits validated against entry "
                       "price, so a profit-locking stop between "
                       "current price and entry (BTC short entry "
                       "47011.4, price ~44338, stop 46750) was "
                       "refused as wrong-side. In trade the stop "
                       "validates against current price.",
        "revert": [(
            "lib/edit.py",
            '    in_trade = (setup.get("status") == "in_trade"',
            '    in_trade = False and (setup.get("status") == "in_trade"',
        )],
        "tests": ["execution/tests/test_edit_cli.py"],
    },
    {
        "id": "markprice-field-invented",
        "date": "2026-12-15",
        "fix": "Dec 15, 2026 derived-mark fix",
        "description": "PR #50 read markPrice from the Bitunix "
                       "pending-positions row; the live row has no "
                       "such field (fake rows invented it), so every "
                       "in-trade stop edit refused live, twice, "
                       "while tests passed. Mark is now derived "
                       "from unrealizedPNL/avgOpenPrice/qty/side, "
                       "the only code path, with live-shape "
                       "fixtures pinning the payload.",
        "revert": [(
            "lib/broker.py",
            "                   current_price=cls._derived_mark(\n"
            "                       side, qty, entry_price, unrealized),",
            "                   current_price=cls._num(row.get(\"markPrice\")),",
        )],
        "tests": ["execution/tests/test_broker.py",
                  "execution/tests/test_edit_cli.py"],
    },
    {
        "id": "tp-trigger-mark-price-wick-miss",
        "date": "2026-12-15",
        "fix": "Dec 15, 2026 TP-last/SL-mark default",
        "description": "TP triggered on MARK_PRICE: the Dec 12, 2026 "
                       "XRP long TP 0.794 never filled when last "
                       "price wicked to 0.7946 because mark never "
                       "reached it. Tony decided Dec 15, 2026: TP "
                       "LAST_PRICE (fills when the chart touches), "
                       "SL stays MARK_PRICE (wick protection); "
                       "reconcile treats stale trigger types as "
                       "drift so same-value edits converge resting "
                       "pairs.",
        "revert": [(
            "lib/broker.py",
            'TP_STOP_TYPE = "LAST_PRICE"',
            'TP_STOP_TYPE = "MARK_PRICE"',
        )],
        "tests": ["execution/tests/test_broker.py",
                  "execution/tests/test_batch_f.py"],
    },
    {
        "id": "line-limit-price-precision",
        "date": "2026-12-15",
        "fix": "Dec 15, 2026 quotePrecision rounding",
        "description": "Checker rounded computed line-limit prices "
                       "to a universal 4 decimals; LTCUSDT "
                       "quotePrecision is 2, so 41.4198 was "
                       "rejected by the venue (code 10002) Dec 15, "
                       "2026. Computed prices now round nearest "
                       "to the symbol quotePrecision from "
                       "trading_pairs, cached, fail loud when "
                       "unreadable.",
        "revert": [(
            "bitunix/check_setup.py",
            "            precision)",
            "            4)",
        )],
        "tests": ["execution/tests/test_line_limit.py"],
    },
    {
        "id": "exit-close-reconciled-closed-other",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 close-intent fix (ADR-0022)",
        "description": "The 16:01 PT exit close submitted, the "
                       "history read missed the just-closed ETH "
                       "position (9 rows), and the 16:31 reconcile "
                       "recorded closed_other instead of an exit "
                       "close (1517.23, -0.48) because nothing on "
                       "file said the monitor had fired the exit. "
                       "A persisted close_intent now attributes "
                       "the reconcile; reverting its classification "
                       "branch reproduces closed_other.",
        "revert": [(
            "lib/position.py",
            "    if intent is not None:\n"
            "        source = (\"exit close intent reconciled from history\"",
            "    if False:\n"
            "        source = (\"exit close intent reconciled from history\"",
        )],
        "tests": ["execution/tests/test_evening_queue_20261218.py"],
    },
    {
        "id": "telegram-indent-collapsed",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 telegram nbsp indent",
        "description": "Telegram HTML collapsed the anchor-pair "
                       "indent under Trigger/Exit lines, so the "
                       "tabbing the owner approved in the report "
                       "never showed on Telegram. Leading spaces "
                       "now render as non-breaking spaces at send "
                       "time; wording unchanged.",
        "revert": [(
            "outbox/publishers.py",
            "    return _LEADING_INDENT.sub(\n"
            "        lambda m: \"&#8195;\" * 2,\n"
            "        rendered)",
            "    return rendered",
        )],
        "tests": ["outbox/tests/test_outbox.py"],
    },
    {
        "id": "telegram-named-nbsp-entity",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 telegram numeric nbsp entity",
        "description": "The indent fix shipped the named &nbsp; "
                       "entity, which Telegram HTML does not "
                       "support (only &lt; &gt; &amp; &quot; and "
                       "numeric entities), so indented reports "
                       "failed to send. Leading spaces now render "
                       "as the numeric &#160; entity.",
        "revert": [(
            "outbox/publishers.py",
            "        lambda m: \"&#8195;\" * 2,",
            "        lambda m: \"&nbsp;\" * len(m.group(0)),",
        )],
        "tests": ["outbox/tests/test_outbox.py"],
    },
    {
        "id": "telegram-indent-too-shallow",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 telegram em-space indent",
        "description": "One non-breaking space per leading space "
                       "rendered the anchor-pair indent too shallow "
                       "on Telegram; the owner picked em spaces "
                       "(option 1). Leading spaces now render as "
                       "numeric em-space entities, a constant "
                       "tab of 2 em for any indented line "
                       "(rescaled proportionally earlier the "
                       "same evening, then made constant at "
                       "10:51 PM PT and narrowed to 2 em at "
                       "11:17 PM PT).",
        "revert": [(
            "outbox/publishers.py",
            "        lambda m: \"&#8195;\" * 2,",
            "        lambda m: \"&#160;\" * len(m.group(0)),",
        )],
        "tests": ["outbox/tests/test_outbox.py"],
    },
    {
        "id": "telegram-anchor-pair-wrap",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 telegram hanging anchor indent",
        "description": "The intraday anchor pair "
                       "(2026-12-17T12 -> 2026-12-18T08 L+ PST) "
                       "was too long for the Telegram bubble and "
                       "wrapped mid-pair. An indented anchor-pair "
                       "line over 40 characters now breaks before "
                       "the arrow with a hanging indent at send "
                       "time; daily pairs stay on one line and no "
                       "other long line breaks.",
        "revert": [(
            "outbox/publishers.py",
            "    return \"\\n\".join(\n"
            "        _hang_anchor_line(line) for line in body.split(\"\\n\"))",
            "    return body  # hanging indent reverted",
        )],
        "tests": ["outbox/tests/test_outbox.py"],
    },
    {
        "id": "telegram-indent-not-constant-tab",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 telegram constant tab",
        "description": "Proportional em-space scaling "
                       "(max(1, round(n / 3))) rendered the "
                       "6-space Exit indent shallower (2 em) "
                       "than the 9-space Trigger indent (3 em), "
                       "and shallow indents at 1 em. The owner "
                       "directed a constant tab (Dec 18, 2026, "
                       "10:51 PM PT): any indented line renders "
                       "2 em spaces, hanging continuation "
                       "included. Reverting to the scaled count "
                       "reproduces the uneven tab.",
        "revert": [(
            "outbox/publishers.py",
            "        lambda m: \"&#8195;\" * 2,",
            "        lambda m: \"&#8195;\" * max(1, round(len(m.group(0)) / 3)),",
        )],
        "tests": ["outbox/tests/test_outbox.py"],
    },
    {
        "id": "telegram-tab-too-deep",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 telegram constant 2 em tab",
        "description": "The constant 3 em tab rendered the "
                       "anchor-pair indent deeper than the owner "
                       "wanted; he directed a switch to a "
                       "constant 2 em tab (Dec 18, 2026, "
                       "11:17 PM PT), any indented line and "
                       "hanging continuation alike. Reverting "
                       "to 3 em reproduces the too-deep tab.",
        "revert": [(
            "outbox/publishers.py",
            "        lambda m: \"&#8195;\" * 2,",
            "        lambda m: \"&#8195;\" * 3,",
        )],
        "tests": ["outbox/tests/test_outbox.py"],
    },
    {
        "id": "exit-wording-missing-trend",
        "date": "2026-12-18",
        "fix": "Dec 18, 2026 exit trend wording",
        "description": "Line exits read 'close above/below the "
                       "line' in the monitor report and 'close "
                       "over the line' in journal/digest/published "
                       "text, while triggers named the trend. The "
                       "owner directed (Dec 18, 2026, 11:21 PM "
                       "PT) the exit noun to be the trend from "
                       "the exit-line slope everywhere: 'above "
                       "downtrend' / 'below uptrend', flat or "
                       "unreadable keeping 'the line'. Reverting "
                       "either helper reproduces the old wording "
                       "on that surface.",
        "revert": [(
            "lib/report.py",
            "        return \"%s close %s %s\" % (\n"
            "            store.exit_timeframe(setup), word,\n"
            "            line_trend_word(ex.get(\"line\")))",
            "        return \"%s close %s the line\" % (\n"
            "            store.exit_timeframe(setup), word)",
        ), (
            "journal/lib.py",
            "        word = \"above\" if direction == \"short\" else \"below\"\n"
            "        trend = line_trend_word(ex.get(\"line\"))\n"
            "        text = (\"%s close %s %s\" % (tf, word, trend) if tf\n"
            "                else \"close %s %s\" % (word, trend))",
            "        word = \"over\" if direction == \"short\" else \"below\"\n"
            "        text = (\"%s close %s the line\" % (tf, word) if tf\n"
            "                else \"close %s the line\" % word)",
        )],
        "tests": ["execution/tests/test_exit_text.py",
                  "journal/tests/test_lib.py"],
    },
    {
        "id": "waiting-line-limit-no-entry-line",
        "date": "2026-12-19",
        "fix": "Dec 19, 2026 waiting line-limit Entry line",
        "description": "A waiting line-limit block showed only "
                       "'Limit: <price>', naming neither the "
                       "line timeframe/trend nor its anchors, "
                       "unlike Trigger/Exit blocks. The owner "
                       "directed (Dec 19, 2026, 11:21 PM PT) "
                       "an Entry line above Limit ('1d "
                       "line-limit uptrend') with the anchor "
                       "pair indented under it; plain limits "
                       "and triggers unchanged, journal Terms "
                       "and digest wording matching (digest "
                       "anchor-free). Reverting the waiting "
                       "branch reproduces the bare Limit.",
        "revert": [(
            "lib/report.py",
            "        elif entry.get(\"wait_kind\") == \"line_limit\":",
            "        elif False:  # Entry line reverted",
        )],
        "tests": ["execution/tests/test_anchor_nomenclature.py"],
    },
    {
        "id": "stated-tp-off-tick",
        "date": "2026-12-19",
        "fix": "Dec 20, 2026 stated-price tick rounding (ADR-0023)",
        "description": "User-stated plain limit/TP/SL prices were "
                       "exact levels and never rounded, while "
                       "computed line-limit prices rounded "
                       "nearest quotePrecision. The Dec 19, 2026 "
                       "BTC long TP stated 47442.56 sits off the "
                       "BTCUSDT tick grid (quotePrecision 1, tick "
                       "0.1), so it could not rest as stated. "
                       "Tony decided Dec 20, 2026: stated prices "
                       "tick-round favorable-side at create/edit "
                       "(buy floor, sell ceil, at most one tick, "
                       "never worse across the level), stored "
                       "setup equals placed price (47442.6), "
                       "confirmation shows stated -> placed, "
                       "over one tick or an unknown tick fails "
                       "loud and asks. Reverting the grid "
                       "rounding reproduces the off-tick stated "
                       "price flowing to storage and placement.",
        "revert": [(
            "lib/instrument.py",
            "    placed = (units.to_integral_value(rounding=rounding) * tick_d)",
            "    placed = stated_d  # tick rounding reverted",
        )],
        "tests": ["execution/tests/test_stated_price_tick.py"],
    },
    {
        "id": "manual-close-no-sanctioned-path",
        "date": "2026-12-20",
        "fix": "Dec 20, 2026 manual market-close CLI (ADR-0024)",
        "description": "Market entry had a sanctioned create/place "
                       "path; manual market exit did not. Manual "
                       "closes were hand-driven broker calls "
                       "(XRP Dec 10/14, LTC Dec 16, BTC Dec 20 "
                       "closed 46500 reconciled closed_other). "
                       "The close CLI locks, validates the exact "
                       "position and scoped TP/SL, persists a "
                       "manual close_intent, closes exact qty, "
                       "verifies, records closed_manual, archives, "
                       "queues the published exit; history lag "
                       "keeps the intent and reconcile attributes "
                       "closed_manual ahead of TP/SL proximity. "
                       "Reverting the manual attribution "
                       "reproduces closed_other/closed_tp for a "
                       "manual fill.",
        "revert": [(
            "lib/position.py",
            '    if intent is not None and intent.get("kind") == "manual":',
            '    if False:  # manual attribution reverted',
        )],
        "tests": ["execution/tests/test_close_cli.py"],
    },
    {
        "id": "setup-mirror-silent-stale",
        "date": "2026-12-20",
        "fix": "Dec 20, 2026 setup mirror auto-refresh (ADR-0028)",
        "description": "The Chart Space Manage pane reads setup "
                       "rows mirrored into the Space DB (separate "
                       "host filesystem), but the mirror refreshed "
                       "only on a manual Sync tap and was labeled "
                       "with nothing but an import time, so setups "
                       "created/edited/filled/closed after the "
                       "last import silently did not show. The fix "
                       "hashes the active setup files canonically "
                       "(lib/setup_mirror.py), announces "
                       "setup_mirror.refresh_needed in the monitor "
                       "handoff and create/edit/close results "
                       "against a recorded marker, carries "
                       "generated_at/source_hash/trigger through "
                       "rows/import/list, and labels a stale or "
                       "unknown-age mirror STALE in the pane with "
                       "an auto-requested sync. Reverting "
                       "refresh_needed to always-False reproduces "
                       "the silent stale: changes announce "
                       "nothing and the mirror ages unlabeled by "
                       "the announcement path.",
        "revert": [(
            "lib/setup_mirror.py",
            '    info["refresh_needed"] = previous != current',
            '    info["refresh_needed"] = False  # silent-stale reverted',
        )],
        "tests": ["execution/tests/test_setup_mirror.py"],
    },
    {
        "id": "setup-overlay-manual-import",
        "date": "2026-12-20",
        "fix": "Dec 20, 2026 automatic TPT setup overlay (ADR-0029)",
        "description": "Active TPT setups reached the Chart "
                       "Space only as Manage rows; painting one "
                       "needed a hand-saved chart-local copy "
                       "(importLiveTrade for the Dec 20 BTC "
                       "long), a second copy that could drift "
                       "from the setup file, and watching "
                       "setups never painted unless drawn and "
                       "saved by hand. The fix projects "
                       "entry/TP/SL/exit geometry through one "
                       "extractor (lib/setup_overlay.py, no "
                       "size/P&L fields), carries it on the "
                       "mirror rows, paints it core-first with "
                       "the template synced, labels a stale "
                       "mirror STALE on the chart itself, and "
                       "suppresses a duplicate chart-local live "
                       "copy. Reverting the live/watching state "
                       "projection reproduces setups painting "
                       "with the wrong distinction.",
        "revert": [(
            "lib/setup_overlay.py",
            '        "state": "live" if live else "watching",',
            '        "state": "watching",  # overlay state reverted',
        )],
        "tests": ["execution/tests/test_setup_overlay.py"],
    },
    {
        "id": "published-bodies-no-anchors",
        "date": "2026-12-20",
        "fix": "Dec 20, 2026 published anchor pairs (ADR-0030)",
        "description": "Anchor pairs rendered in the monitor "
                       "report and journal Terms but published "
                       "entry, exit, and digest bodies omitted "
                       "them, so Discord/Telegram readers could "
                       "not see which line a Trigger/Entry/Exit "
                       "named. Tony asked Dec 20, 2026, 10:35 PM "
                       "PT for the pair indented under the "
                       "condition in published bodies (daily UTC, "
                       "intraday PT, no venue/size/P&L), with the "
                       "indent surviving Discord markdown as a "
                       "constant 2 em tab at send time, matching "
                       "Telegram. Reverting the published entry "
                       "condition lines reproduces the anchor-free "
                       "published body.",
        "revert": [(
            "journal/lib.py",
            "    lines += published_entry_condition_lines(setup, zone)\n"
            "    lines.append(\"Entry: %s\" % format_price(setup.get(\"entry_price\")))",
            "    lines.append(\"Entry: %s\" % format_price(setup.get(\"entry_price\")))",
        )],
        "tests": ["journal/tests/test_lib.py"],
    },
    {
        "id": "lazy-indicators-eager-compute",
        "date": "2026-12-20",
        "fix": "Dec 20 2026 lazy indicators (chart ADR lazy-indicators)",
        "description": "Every chart dataset computed FVGs, trend "
                       "candidates, and defended opens whether "
                       "or not Tony had them selected, and the "
                       "client precomputed midpoint dots on "
                       "every dataset; trendlines alone were "
                       "~35ms of a ~35ms 181-bar dataset, paid "
                       "even with Trends off. The fix computes "
                       "only selected groups (sub-toggles share "
                       "a group), stamps computedIndicators + "
                       "barKey, caches per symbol/timeframe/"
                       "barKey/group in core, the Space dataset "
                       "cache, and the client midpoint cache; "
                       "toggle-on computes just the missing "
                       "group from cached bars and a new closed "
                       "bar invalidates by barKey. Reverting "
                       "dataset() to compute every group "
                       "reproduces the eager cost.",
        "revert": [(
            "chart/core/analysis_chart.py",
            "    selected=normalize_indicators(indicators)\n"
            "    closed=closed_count(tf,rows)",
            "    selected=INDICATOR_GROUPS  # eager compute reverted\n"
            "    closed=closed_count(tf,rows)",
        )],
        "tests": ["chart/tests/test_lazy_indicators.py"],
    },
    {
        "id": "stale-probe-publish-lag-blind",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 stale-probe exponential retry (lib/health.py)",
        "description": "The Dec 22, 2026 00:01 PT monitor run "
                       "probed ETH 4h one minute after the "
                       "midnight PT close (1453.01 over the "
                       "1448.02 trigger), but Bitunix spot "
                       "kline had not yet published the "
                       "just-closed bar: newest closed bar "
                       "opened 00:00 UTC, 241 min old, so 4h "
                       "went blind and every 4h setup skipped "
                       "the run, though the chart showed the "
                       "bar moments later. The fix re-runs the "
                       "checker fetch on a stale Bitunix probe "
                       "with exponential backoff (2/4/8/16/32s, "
                       "62s bound) before marking blind; a "
                       "fresh retry replaces the cached probe. "
                       "Reverting the retry delays to empty "
                       "reproduces the one-probe blind skip.",
        "revert": [(
            "lib/health.py",
            "STALE_PROBE_RETRY_DELAYS = instrument_api.BACKOFF_DELAYS",
            "STALE_PROBE_RETRY_DELAYS = ()  # publish-lag retry reverted",
        )],
        "tests": ["execution/tests/test_health.py"],
    },
    {
        "id": "publish-lag-synth-closed-bar",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 closed-bar synthesis from 30m sub-bars "
               "(lib/instrument.py fetch_bars)",
        "description": "The retry deploy still went blind Dec 22, "
                       "2026: at 00:13 PT the ETH 4h newest closed "
                       "bar was still 00:00 UTC (253 min old) after "
                       "5 retries, because spot kline publish lag "
                       "ran ~14 minutes, past the 62s retry bound. "
                       "The chart's 04:00 UTC candle was its live "
                       "candle aggregated from complete 30m spot "
                       "bars, and aggregating those sub-bars "
                       "reproduced the later-published 4h bar "
                       "exactly. The fix aggregates the missing "
                       "newest closed bar from complete same-source "
                       "30m sub-bars in fetch_bars; incomplete "
                       "coverage or a deeper gap never synthesizes. "
                       "Reverting the synthesis guard reproduces "
                       "the blind skip.",
        "revert": [(
            "lib/instrument.py",
            "        if newest != expected - dt.timedelta(seconds=interval):",
            "        if True:  # publish-lag synthesis reverted",
        )],
        "tests": ["execution/tests/test_instrument.py"],
    },
    {
        "id": "health-probe-blind-after-synth",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 health probe reads newest bar identity "
               "and the same synthesis/source directly "
               "(lib/checker.py, lib/health.py)",
        "description": "Still blind Dec 22, 2026 at 00:17 PT "
                       "after the synthesis merge: the health "
                       "probe's newest closed bar read 00:00 UTC "
                       "(257 min old) after all 5 retries, though "
                       "fetch_bars synthesis had the 04:00 bar "
                       "from complete 30m sub-bars. The probe "
                       "verdict never saw synthesis: "
                       "newest_closed_bar preferred "
                       "closed_bar_utc, the EVALUATED bar (the "
                       "creation bar when it triggered first), "
                       "over the bar identity carrying the newest "
                       "fetched bar. The fix reads the bar "
                       "identity first (closed_bar_utc only as "
                       "fallback) and, before blinding, the probe "
                       "reads the same synthesis/source directly "
                       "through the setup's Instrument, re-running "
                       "the checker once so the cached probe "
                       "carries the fresh bar. Reverting the "
                       "identity precedence reproduces the blind "
                       "probe on a fresh feed.",
        "revert": [(
            "lib/checker.py",
            "    newest = checker_out.get(\"newest_closed_bar\")\n"
            "    if isinstance(newest, dict) and newest.get(\"open_utc\"):",
            "    newest = None  # identity precedence reverted\n"
            "    if False:",
        )],
        "tests": ["execution/tests/test_health.py",
                  "execution/tests/test_candle_contract.py"],
    },
    {
        "id": "past-target-prior-bar-eth",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 past-target judged on newest trigger "
               "close/current, never creation/prior bar "
               "(bitunix/check_setup.py, ibkr/check_setup.py)",
        "description": "ETH long 4h close over 1448.02, target "
                       "1480.45, created Dec 21 23:54 PT. The "
                       "00:21 PT Dec 22 monitor archived it "
                       "closed_past_target on the prior/creation "
                       "4h close 1508.42, though the trigger "
                       "close was 1453.01 and current 1453.35, "
                       "both inside the target. The candidate "
                       "walk returned past_target on the first "
                       "(creation) candidate. The fix checks "
                       "past-target only on the newest close "
                       "(mental winner) and lets a prior bar "
                       "beyond the target fall through; the "
                       "placement guard still closes a genuinely "
                       "past-target current price. Reverting the "
                       "newest-only check reproduces the archive.",
        "revert": [(
            "bitunix/check_setup.py",
            "        if status == \"trigger\":",
            "        if status != \"no_trigger\":  # prior past-target wins again",
        )],
        "tests": ["execution/tests/test_checker_units.py"],
    },
    {
        "id": "candle-role-conflation",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 candle contract (ADR-0031): role fields, "
               "fresh now_price guard, monotonic watermarks, crypto "
               "bar normalization",
        "description": "Checker output conflated candle roles: "
                       "closed_bar_utc was the EVALUATED bar, "
                       "exit_bar_utc was the hit bar for a price "
                       "exit but the newest bar for a line exit, "
                       "and the placement guard fell back to the "
                       "evaluated close when now_price was unread, "
                       "judging a current-price rule on a past "
                       "candle. Watermark setters overwrote "
                       "unconditionally, so a stale output could "
                       "move a watermark backward. The contract "
                       "names evaluated/newest/recent/exit-newest/"
                       "exit-hit bars explicitly, requires a fresh "
                       "now_price (+asof) at the guard, makes "
                       "watermarks max(existing, stamp), and "
                       "normalizes Bitunix bars (forming dropped, "
                       "sorted, deduped, grid-checked). Reverting "
                       "the guard to the evaluated-close fallback "
                       "reproduces the wrong-candle placement.",
        "revert": [(
            "lib/placement.py",
            "    current = _fresh_now_price(checker_out, now=now)",
            "    current = checker_out.get(\"now_price\") or "
            "checker_out.get(\"close\")  # evaluated-close fallback",
        )],
        "tests": ["execution/tests/test_candle_contract.py"],
    },
    {
        "id": "checker-outside-lib",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 checkers import only the repo's own lib/ "
               "(bitunix/check_setup.py, ibkr/check_setup.py)",
        "description": "Both checkers preferred a goals/monitor/lib "
                       "folder outside the repo over the repo's own "
                       "lib/, so a leftover copy there would silently "
                       "replace deployed code. Found by code audit; no "
                       "such folder existed on the machine at fix "
                       "time. Reverting puts the outside folder first "
                       "on the import path again.",
        "revert": [(
            "bitunix/check_setup.py",
            "import instrument  # noqa: E402  (shared Instrument "
            "abstraction, Dec 10)",
            "sys.path.insert(0, os.path.join(os.path.abspath(__file__)"
            ".rsplit(os.sep, 4)[0], \"goals\", \"monitor\", \"lib\"))\n"
            "import instrument  # noqa: E402",
        )],
        "tests": ["execution/tests/test_checker_import_path.py"],
    },
    {
        "id": "lost-entry-response-forgotten",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 order and partial-fill safety (ADR-0032)",
        "description": "Found by code reading, not seen live. A market "
                       "entry whose response was lost was only looked "
                       "for when the trigger fired again: no_trigger "
                       "went back to watching and past_target or "
                       "expiry could archive the setup over a live "
                       "position. The gate settles the intent before "
                       "anything else runs.",
        "revert": [(
            'execution/monitor.py',
            '            and placement.resolve_placement_intent(\n                ctx, setup) == "in_trade":',
            '            and False:',
        )],
        "tests": ["execution/tests/test_order_safety.py"],
    },
    {
        "id": "order-status-read-two-ways",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 order and partial-fill safety (ADR-0032)",
        "description": "Found by code reading, not seen live. REJECTED "
                       "read as gone before a re-place but as still "
                       "resting in fill detection and expiry, so a "
                       "rejected limit was watched forever. One "
                       "classifier, order_state, reads every status.",
        "revert": [(
            'lib/broker.py',
            '                "cancelled": "gone", "rejected": "gone"},\n    "ibkr"',
            '                "cancelled": "gone", "rejected": "resting"},\n    "ibkr"',
        )],
        "tests": ["execution/tests/test_order_safety.py"],
    },
    {
        "id": "partial-archived-at-max-wait",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 order and partial-fill safety (ADR-0032)",
        "description": "Found by code reading, not seen live. Expiry "
                       "only looked for a partial when an order_id "
                       "existed, so a partial whose re-place was "
                       "rejected was archived as expired with the "
                       "position open and unmanaged.",
        "revert": [(
            'lib/position.py',
            '    elif placement.holds_fill(setup):\n',
            '    elif False:\n',
        ), (
            'execution/monitor.py',
            '        placement.refuse_archive_with_partial(\n            setup, "as %s" % new_status)\n',
            '        pass  # backstop removed\n',
        )],
        "tests": ["execution/tests/test_order_safety.py"],
    },
    {
        "id": "fill-during-cancel-archived",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 order and partial-fill safety (ADR-0032)",
        "description": "Found by code reading, not seen live. A fill "
                       "landing between the last order read and the "
                       "expiry (or past-target) cancel was never "
                       "looked at, so the setup was archived over the "
                       "filled part.",
        "revert": [(
            'lib/placement.py',
            '    return total_filled_qty(setup, detail) or 0\n',
            '    return 0  # trust the read from before the cancel\n',
        )],
        "tests": ["execution/tests/test_order_safety.py"],
    },
    {
        "id": "exit-judged-on-trigger-feed",
        "date": "2026-12-22",
        "fix": "ADR-0033 needed timeframes by role "
               "(lib/setup.py needed_timeframes)",
        "description": "Found by code review, not a live loss. Health "
                       "and the run loop judged staleness on the "
                       "trigger timeframe only. A trade with a 4h "
                       "trigger and a 30m exit lost its exit check "
                       "while 4h was stale, and ran it on stale bars "
                       "while 30m was. The revert makes an in-trade "
                       "setup need its trigger feed again.",
        "revert": [(
            "lib/setup.py",
            "        return (exit_role,)\n",
            "        return (trigger,)\n",
        )],
        "tests": ["execution/tests/test_exit_coverage.py"],
    },
    {
        "id": "partial-exit-lost-on-stale-trigger",
        "date": "2026-12-22",
        "fix": "ADR-0033 partial exit managed when only the "
               "trigger feed is stale (execution/monitor.py)",
        "description": "Found by code review. A watching setup holding"
                       " a partial ran order lifecycle only while its "
                       "trigger feed was stale, so the partial's "
                       "close-based exit went unevaluated on fresh "
                       "exit bars. The revert returns after lifecycle.",
        "revert": [(
            "execution/monitor.py",
            "            blind = exit_blind or not exit_feed_probed\n",
            "            pass  # the trigger feed decides\n",
        )],
        "tests": ["execution/tests/test_exit_coverage.py"],
    },
    {
        "id": "blind-in-trade-close-unseen",
        "date": "2026-12-22",
        "fix": "ADR-0033 TP/SL close check while bars are "
               "stale (lib/position.py check_close_blind)",
        "description": "Found by code review. A position whose TP or "
                       "SL filled while its bars were stale stayed "
                       "LIVE (unverified) until the feed recovered, "
                       "holding its cap slot, though the order API "
                       "could answer. The revert returns in_trade "
                       "without reading it.",
        "revert": [(
            "lib/position.py",
            "    if setup[\"venue\"] != \"bitunix\":\n"
            "        return \"in_trade\"\n"
            "    before",
            "    if setup[\"venue\"]:\n"
            "        return \"in_trade\"\n"
            "    before",
        )],
        "tests": ["execution/tests/test_exit_coverage.py"],
    },
    {
        "id": "adopted-fill-skips-exit-bars",
        "date": "2026-12-22",
        "fix": "ADR-0033 adopted fill keeps its fill-time exit"
               " watermark (lib/entry.py)",
        "description": "Found by code review. Adopting a lost-response"
                       " market fill seeded the exit watermark from "
                       "the fill time, then the entry flow pushed it "
                       "to the newest bar, so exit bars that closed "
                       "between the fill and the adoption were never "
                       "walked. The revert re-seeds every entry.",
        "revert": [(
            "lib/entry.py",
            "        if result.adopted:\n",
            "        if False:\n",
        )],
        "tests": ["execution/tests/test_exit_coverage.py"],
    },
    {
        "id": "trigger-watermark-read-as-fill-seed",
        "date": "2026-12-22",
        "fix": "ADR-0033 a shared-timeframe trigger watermark "
               "is not a fill seed (lib/placement.py)",
        "description": "Found while building the adopted-fill fix. "
                       "With the exit on the trigger timeframe both "
                       "roles share one watermark key, and seeding "
                       "kept the last bar the trigger evaluated as if "
                       "it were an earlier fill seed. Once the push to"
                       " the newest bar was gone, the exit walk would "
                       "have covered pre-entry bars. The revert keeps "
                       "any stored value.",
        "revert": [(
            "lib/placement.py",
            "    if existing and not _trigger_owns_exit_watermark(setup):\n",
            "    if existing:\n",
        )],
        "tests": ["execution/tests/test_exit_coverage.py"],
    },
    {
        "id": "older-bar-reads-as-new",
        "date": "2026-12-22",
        "fix": "ADR-0033 newest <= stored is already evaluated"
               " (lib/checker_common.py)",
        "description": "Found by code review. The already-evaluated "
                       "check tested equality only, so a feed serving "
                       "a bar older than the stored watermark re-fired"
                       " the trigger on it. The stale-feed check "
                       "usually hides this. The revert restores "
                       "equality.",
        "revert": [(
            "lib/checker_common.py",
            "        newest.replace(\"Z\", \"+00:00\")) <= stored_dt",
            "        newest.replace(\"Z\", \"+00:00\")) == stored_dt",
        )],
        "tests": ["execution/tests/test_exit_coverage.py"],
    },
    {
        "id": 'stale-move-intent-hides-old-fill',
        "date": "2026-12-22",
        "fix": "ADR-0032 recorded order read before its replacement's intent",
        "description": "Found by review before merge. A move's old order filled under the cancel; settling the leftover intent first saw the fill as an ambiguous replacement and wedged the setup in watching with its exit unmanaged.",
        "revert": [(
            'lib/placement.py',
            '    if recorded_state == "filled":\n',
            '    if False:\n',
        )],
        "tests": ["execution/tests/test_order_exit_interactions.py"],
    },
    {
        "id": 'adopted-fill-walks-pre-entry-bars',
        "date": "2026-12-22",
        "fix": "ADR-0033 submission time bounds an adopted fill's exit walk",
        "description": 'Found by review before merge. An adopted fill with no venue fill time left the exit watermark unseeded, so the next run could close the trade on an exit bar from before the entry.',
        "revert": [(
            'lib/placement.py',
            '(t for t in (checked, sent_at) if t is not None)',
            '(t for t in (checked,) if t is not None)',
        )],
        "tests": ["execution/tests/test_order_exit_interactions.py"],
    },
    {
        "id": 'cme-daily-exit-stale-on-monday',
        "date": "2026-12-22",
        "fix": 'ADR-0033 IBKR exit freshness follows the session',
        "description": "Found by review before merge. Probing the exit timeframe with a flat 24h rule called Friday's CME daily bar stale all Monday, blinding a healthy trade.",
        "revert": [(
            'lib/health.py',
            '        return newest >= expected\n',
            '        return False\n',
        )],
        "tests": ["execution/tests/test_order_exit_interactions.py"],
    },
    {
        "id": 'repair-fill-exits-on-stale-bars',
        "date": "2026-12-22",
        "fix": 'ADR-0033 a fill found by edit repair is judged on its exit feed',
        "description": 'Found by review. When edit repair recorded a fill and then failed its TP/SL step, the exit was evaluated although its bars were stale.',
        "revert": [(
            'execution/monitor.py',
            '            blind = exit_blind or not exit_feed_probed\n',
            '            pass\n',
        )],
        "tests": ["execution/tests/test_order_exit_interactions.py"],
    },
    {
        "id": "move-over-places-fill-under-cancel",
        "date": "2026-12-22",
        "fix": "ADR-0034 a move re-reads the fill after its cancel "
               "(lib/placement.py)",
        "description": "Found by code review. A line-limit move sized "
                       "its replacement from the fill read before the "
                       "cancel, so quantity that filled in between was "
                       "placed again and the position could exceed the "
                       "setup size. The revert skips the second read.",
        "revert": [(
            "lib/placement.py",
            "    if want.live and not ctx.dry_run:\n",
            "    if False:\n",
        )],
        "tests": ["execution/tests/test_submit_path.py"],
    },
    {
        "id": "move-crash-keeps-cancelled-order-id",
        "date": "2026-12-22",
        "fix": "ADR-0034 the old order_id leaves the file in the save "
               "that counts its fill (lib/placement.py)",
        "description": "Found while merging the submit paths. A run that "
                       "died between a move's cancel and recording its "
                       "replacement left the cancelled order_id on file, "
                       "and the next run archived the setup or counted "
                       "the old fill wrongly. The revert keeps the id.",
        "revert": [(
            "lib/placement.py",
            "    setup.pop(\"order_id\", None)\n"
            "    return None\n",
            "    return None\n",
        )],
        "tests": ["execution/tests/test_submit_path.py"],
    },
    {
        "id": "order-not-found-yet-read-as-absent",
        "date": "2026-12-22",
        "fix": "ADR-0035 code 20007 is unknown (lib/broker.py)",
        "description": "Found by the Dec 22 test audit (F1). After a "
                       "lost reply, code 20007 'not found, try later' "
                       "read as no order, and a second one was sent. "
                       "The revert lets it fall through to the not-"
                       "found text.",
        "revert": [(
            "lib/broker.py",
            "            if venue_error_code(e) == OrderUnknownError.code:\n",
            "            if False:\n",
        )],
        "tests": ["execution/tests/test_e2e_orders.py"],
    },
    {
        "id": "short-filled-entry-never-exits",
        "date": "2026-12-22",
        "fix": "ADR-0035 match what the entry order filled "
               "(lib/placement.py)",
        "description": "Found by the Dec 22 test audit (F2). A market "
                       "entry that filled in part got no position_id, "
                       "so its exit closed nothing. The revert matches"
                       " the full setup size only.",
        "revert": [(
            "lib/placement.py",
            "    matches = [p for p in positions\n"
            "               if brk.position_matches(setup, p, qty=filled)]",
            "    matches = [p for p in positions\n"
            "               if brk.position_matches(setup, p)]",
        ), (
            "lib/placement.py",
            "            if filled:\n"
            "                pos",
            "            if False:\n"
            "                pos",
        )],
        "tests": ["execution/tests/test_e2e_orders.py"],
    },
    {
        "id": "close-before-first-look-stuck-in-trade",
        "date": "2026-12-22",
        "fix": "ADR-0035 attribute the close from history "
               "(lib/placement.py)",
        "description": "Found by the Dec 22 test audit (F3). A "
                       "position not visible at entry that hit its "
                       "target before the next run left the setup "
                       "in_trade for good. The revert skips the "
                       "history lookup.",
        "revert": [(
            "lib/placement.py",
            "        if filled_at is not None:\n"
            "            row = brk",
            "        if False:\n"
            "            row = brk",
        )],
        "tests": ["execution/tests/test_e2e_orders.py"],
    },
    {
        "id": "anchor-refusal-read-as-crash",
        "date": "2026-12-22",
        "fix": "ADR-0035 a refusal is an answer (lib/checker.py)",
        "description": "Found by the Dec 22 test audit (F4). The "
                       "checker exits 1 on a refusal, so run_checker "
                       "raised and the pairing refusal was never "
                       "reported. The revert drops the refusal case.",
        "revert": [(
            "lib/checker.py",
            "            if anchor_check and d.get(\"status\") == \"anchor_refused\":\n",
            "            if False:\n",
        )],
        "tests": ["execution/tests/test_e2e_checker.py"],
    },
    {
        "id": "anchor-feed-outage-read-as-refusal",
        "date": "2026-12-22",
        "fix": "ADR-0035 unreadable anchor bars are an error "
               "(bitunix/check_setup.py)",
        "description": "Found while fixing F4. An unreachable anchor "
                       "feed was called a refusal, which uses the "
                       "trigger up. The revert restores the refusal.",
        "revert": [(
            "bitunix/check_setup.py",
            "                err(\"bitunix %s unreachable: %s\" % (bar_source, e),\n"
            "                    setup=setup_id)",
            "                return [], True, (\"bitunix %s unreachable: %s\"\n"
            "                                  % (bar_source, e))",
        )],
        "tests": ["execution/tests/test_e2e_checker.py"],
    },
    {
        "id": "http-error-loses-venue-code",
        "date": "2026-12-22",
        "fix": "ADR-0035 the signer's error body is kept "
               "(lib/venue.py)",
        "description": "Found by the Dec 22 transport tests. The "
                       "signer prints the venue's error body and exits"
                       " 1 on an HTTP error, and the transport dropped"
                       " it, so a clear rejection looked like an "
                       "unknown outcome. The revert drops the body.",
        "revert": [(
            "lib/venue.py",
            "            raise _signer_failure(e) from e",
            "            raise",
        )],
        "tests": ["execution/tests/test_e2e_transport.py"],
    },
    {
        "id": "transport-not-found-read-as-no-order",
        "date": "2026-12-22",
        "fix": "ADR-0035 only the venue's own words can say an order "
               "is absent (lib/broker.py)",
        "description": "Found in review of the transport fix. An SSH "
                       "'command not found' or a gateway's 404 page "
                       "during an order lookup read as no such order, so "
                       "a second one was sent. The revert drops the "
                       "check on who said it.",
        "revert": [(
            "lib/broker.py",
            "            if getattr(e, \"not_from_venue\", False):\n",
            "            if False:\n",
        )],
        "tests": ["execution/tests/test_e2e_transport.py"],
    },
    {
        "id": "feed-down-position-unlisted",
        "date": "2026-12-22",
        "fix": "ADR-0036 feed-down ERROR block and five-minute "
               "retries (execution/monitor.py, lib/report.py, "
               "lib/feed_retry.py)",
        "description": "Found by the Dec 22 test audit: a checker "
                       "feed error on an open position dropped it "
                       "from the report entirely, a stale exit feed "
                       "rendered it LIVE (unverified), and neither "
                       "was rechecked until the next 30-minute poll. "
                       "The revert disables the feed-down "
                       "collector, so no ERROR block collects and no "
                       "retry window schedules.",
        "revert": [(
            "lib/report.py",
            "    sid = setup.get(\"id\")\n"
            "    reasons = getattr(ctx, \"feed_down_reasons\", None)",
            "    return\n"
            "    sid = setup.get(\"id\")\n"
            "    reasons = getattr(ctx, \"feed_down_reasons\", None)",
        )],
        "tests": ["execution/tests/test_feed_retry.py",
                  "execution/tests/test_e2e_checker.py"],
    },
    {
        "id": "partial-gone-archived-unsettled",
        "date": "2026-12-22",
        "fix": "ADR-0037 a gone partial settles before anything else "
               "(execution/monitor.py, lib/position.py)",
        "description": "Found by the Dec 22 simplification audit. A "
                       "0.02 limit filled 0.008, the TP closed that "
                       "part, and the 0.012 kept resting, watched "
                       "silently. When it filled, the monitor took the "
                       "old position's history row for the close and "
                       "archived with 0.012 open. The revert drops "
                       "the settle step for a waiting partial.",
        "revert": [(
            "execution/monitor.py",
            "        taken = position_mgr.take_recorded_partial(\n"
            "            ctx, setup, exit_blind=exit_blind)",
            "        taken = None",
        )],
        "tests": ["execution/tests/test_e2e_partials.py"],
    },
    {
        "id": "archive-with-entry-resting",
        "date": "2026-12-22",
        "fix": "ADR-0037 cancel the rest of the entry and read it "
               "again before archiving (lib/position.py)",
        "description": "Same audit. A recorded position that is gone "
                       "was archived while the rest of its entry still "
                       "rested on the exchange. The revert skips the "
                       "cancel and re-read.",
        "revert": [(
            "lib/position.py",
            "    filled = _cancel_rest_of_entry(ctx, setup, brk)",
            "    filled = _recorded_qty(setup)",
        )],
        "tests": ["execution/tests/test_e2e_partials.py"],
    },
    {
        "id": "archive-filled-not-closed",
        "date": "2026-12-22",
        "fix": "ADR-0037 filled must equal closed (lib/position.py)",
        "description": "Same audit. The remainder filled as a new "
                       "position after the TP closed the first part; "
                       "the close was archived although our orders "
                       "filled more than closed. The revert drops the "
                       "quantity check.",
        "revert": [(
            "lib/position.py",
            "    _require_filled_is_closed(setup, filled, rec)\n",
            "",
        )],
        "tests": ["execution/tests/test_e2e_partials.py"],
    },
    {
        "id": "short-close-archived",
        "date": "2026-12-22",
        "fix": "ADR-0037 the position must read gone after our close "
               "(lib/position.py)",
        "description": "Brief workflow 3, not seen live. A market close "
                       "that fills short, if the venue lists a history "
                       "row for the position anyway, was archived with "
                       "the rest open and its TP/SL cancelled. The "
                       "revert drops the re-read.",
        "revert": [(
            "lib/position.py",
            "    if left is not None:\n        raise SetupError(\n"
            "            \"close order %s left",
            "    if False:\n        raise SetupError(\n"
            "            \"close order %s left",
        )],
        "tests": ["execution/tests/test_e2e_partials.py"],
    },
    {
        "id": "completed-partial-keeps-partial-qty",
        "date": "2026-12-22",
        "fix": "ADR-0037 a completed partial records the full size "
               "(lib/placement.py)",
        "description": "Same audit. A limit that filled 0.008, then the "
                       "rest of the same order, kept filled_qty 0.008, "
                       "so close.py refused the trade. The revert "
                       "records nothing on the full fill again.",
        "revert": [(
            "lib/placement.py",
            "        setup[\"filled_qty\"] = round(\n"
            "            filled or held or float(setup[\"filled_qty\"]), 9)\n",
            "",
        )],
        "tests": ["execution/tests/test_e2e_partials.py"],
    },
    {
        "id": "partial-left-waiting",
        "date": "2026-12-22",
        "fix": "ADR-0038 a partial fill is the whole trade "
               "(lib/placement.py)",
        "description": "Dec 22 simplification audit. A partly filled "
                       "limit stayed watching with the rest on the "
                       "exchange, half entry and half position, which "
                       "every later step had to special-case. The "
                       "revert records the partial and keeps waiting.",
        "revert": [(
            "lib/placement.py",
            "        return take_partial(ctx, setup, oid, detail, label, "
            "_checker_out())\n    _note",
            "        _record_partial_position(ctx, setup, detail)\n    _note",
        )],
        "tests": ["execution/tests/test_partial_is_trade.py"],
    },
    {
        "id": "partial-fill-under-cancel-uncounted",
        "date": "2026-12-22",
        "fix": "ADR-0038 the order is read again after the cancel "
               "(lib/placement.py entry_order_off)",
        "description": "Not seen live. More of the entry can fill while "
                       "the rest is being cancelled; trusting the read "
                       "from before the cancel would guard less than is "
                       "held, or miss that the cancel did not take.",
        "revert": [(
            "lib/placement.py",
            "    if ctx.dry_run:\n        return detail\n    try:\n"
            "        detail = brk.order_detail(oid)\n",
            "    return detail\n    try:\n"
            "        detail = brk.order_detail(oid)\n",
        )],
        "tests": ["execution/tests/test_partial_is_trade.py"],
    },
    {
        "id": "close-cli-refuses-partial-trade",
        "date": "2026-12-22",
        "fix": "ADR-0038 close.py closes what filled (execution/close.py)",
        "description": "Dec 22 simplification audit. close.py refused any "
                       "trade whose filled quantity differed from the "
                       "setup size, so a partial trade could not be "
                       "closed by command. The revert refuses again.",
        "revert": [(
            "execution/close.py",
            "        entry_error = _check_partial_entry(setup, brk, "
            "expected_qty, out)",
            "        entry_error = \"partial exposure is ambiguous\"",
        )],
        "tests": ["execution/tests/test_partial_is_trade.py"],
    },
    {
        "id": "partial-tpsl-sized-to-order",
        "date": "2026-12-22",
        "fix": "ADR-0038 TP/SL follow the filled quantity (lib/edit.py "
               "follow_filled_qty)",
        "description": "Not seen live. The TP/SL ride the entry order, "
                       "so they may be sized to the order, not to what "
                       "filled. The revert leaves them as they rest.",
        "revert": [(
            "execution/monitor.py",
            "            edit_ops.follow_filled_qty(ctx, setup)",
            "            pass",
        )],
        "tests": ["execution/tests/test_partial_is_trade.py"],
    },
    {
        "id": "partial-entry-trouble-stops-exit",
        "date": "2026-12-22",
        "fix": "ADR-0038 the exit runs while the entry is unsettled "
               "(lib/position.py take_recorded_partial)",
        "description": "Found while building ADR-0038. An unreadable "
                       "entry order stopped the setup before the exit "
                       "check of its open position. The revert stops "
                       "there again.",
        "revert": [(
            "lib/position.py",
            "        if exit_blind or not _recorded_position_open"
            "(ctx, setup):\n"
            "            raise\n",
            "        raise\n",
        )],
        "tests": ["execution/tests/test_partial_is_trade.py"],
    },
    {
        "id": "place-cli-resends-lost-order",
        "date": "2026-12-22",
        "fix": "ADR-0039 every caller settles first "
               "(lib/placement.py)",
        "description": "place.py run again after a lost reply "
                       "reaches place() without the monitor's check. "
                       "The revert skips its look at the lost order, "
                       "so a second one is sent. Not seen live.",
        "revert": [(
            "lib/placement.py",
            "    # their only look. Absent: the same clientId is reused below.\n"
            "    found = reconcile_placement_intent(ctx, setup)\n",
            "    # their only look. Absent: the same clientId is reused below.\n"
            "    found = None\n",
        )],
        "tests": ["execution/tests/test_e2e_orders.py"],
    },
    {
        "id": "move-resends-lost-order",
        "date": "2026-12-22",
        "fix": "ADR-0039 every caller settles first "
               "(lib/placement.py)",
        "description": "A move whose replacement's reply was lost is "
                       "asked for again. The revert skips the look, "
                       "and the move sends a second replacement. Not "
                       "seen live.",
        "revert": [(
            "lib/placement.py",
            "    # their only look. Absent: the same clientId is reused below.\n"
            "    found = reconcile_placement_intent(ctx, setup)\n",
            "    found = None if kind == \"move_limit\" \\\n"
            "        else reconcile_placement_intent(ctx, setup)\n",
        )],
        "tests": ["execution/tests/test_lost_orders.py"],
    },
    {
        "id": "re-place-resends-lost-order",
        "date": "2026-12-22",
        "fix": "ADR-0039 every caller settles first "
               "(lib/placement.py)",
        "description": "A plain limit is placed again while its "
                       "earlier order's fate is unknown. The revert "
                       "skips the look and sends a second one. Not "
                       "seen live.",
        "revert": [(
            "lib/placement.py",
            "    # their only look. Absent: the same clientId is reused below.\n"
            "    found = reconcile_placement_intent(ctx, setup)\n",
            "    found = None if kind == \"replace_limit\" \\\n"
            "        else reconcile_placement_intent(ctx, setup)\n",
        )],
        "tests": ["execution/tests/test_lost_orders.py"],
    },
    {
        "id": "edit-repair-ignores-lost-replacement",
        "date": "2026-12-22",
        "fix": "ADR-0039 every caller settles first "
               "(lib/edit.py)",
        "description": "An edit's repair finds the old order "
                       "cancelled while its replacement may rest. "
                       "The revert skips the look, so the found "
                       "replacement is not taken as the move. Not "
                       "seen live.",
        "revert": [(
            "lib/edit.py",
            "    found = placement.reconcile_placement_intent(ctx, setup)\n",
            "    found = None\n",
        )],
        "tests": ["execution/tests/test_lost_orders.py"],
    },
    {
        "id": "bitunix-fetch-connection-drop",
        "date": "2026-12-22",
        "fix": "Dec 22, 2026 fetch connection-drop retry "
               "(lib/instrument.py http_get_json)",
        "description": "Bitunix spot public kline dropped "
                       "connections intermittently from 03:31 PT "
                       "(IncompleteRead / RemoteDisconnected), "
                       "erroring the LTC live exit check while a "
                       "retry seconds later got through. The fix "
                       "retries connection drops only, on the "
                       "shared 2/4/8 backoff rungs, never HTTP "
                       "status or bad payload. Reverting the "
                       "fetch rungs to empty reproduces the "
                       "single-attempt drop.",
        "revert": [(
            "lib/instrument.py",
            "FETCH_RETRY_DELAYS = BACKOFF_DELAYS[:3]",
            "FETCH_RETRY_DELAYS = ()  # fetch retry reverted",
        )],
        "tests": ["execution/tests/test_instrument.py"],
    },
    {
        "id": "bitunix-spot-cloudflare-identity-drop",
        "date": "2026-12-23",
        "fix": "Option A gzip+Accept, IncompleteRead salvage, "
               "Cloudflare challenge 403 retry "
               "(lib/instrument.py http_get_json, chart core mirror)",
        "description": "Spot host behind Cloudflare dropped "
                       "urllib identity-encoding requests through "
                       "rotating egress (~25% usable Dec 23 probes; "
                       "30/118 run logs exhausted 4 attempts). "
                       "Complete JSON arrived with only the chunked "
                       "terminator lost; some exits got challenge "
                       "403s never retried. Reverting the gzip "
                       "header reproduces the fingerprint.",
        "revert": [(
            "lib/instrument.py",
            '"Accept-Encoding": "gzip"',
            '"Accept-Encoding": "identity"',
        )],
        "tests": ["execution/tests/test_instrument.py"],
    },
]
