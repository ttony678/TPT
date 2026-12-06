# Prompt: TP/SL signed distance only on live trades (Nov 26, 2026)

## What the user wants

The signed-distance parenthetical on TP/SL lines, e.g. `TP: 44 (+0.7)` / `TP: 0.98 (+0.0)`, appears **only in live (in-trade) blocks**. Waiting blocks show the plain level with no distance: `TP: 0.98`. Same rule for an SL line if a waiting block ever renders one (plain level, no distance).

The user's words (Nov 26 09:43): "I meant remove the (+- diff) on any TP or SL. That's only for live trades."

## Context: what just happened

The user first asked to dedup the waiting block, and I removed its Status line (correct, keep that). He then asked to drop the `(waiting)` from the waiting header, and I did. He corrected me: he likes the `(waiting)` header, and what he actually meant was the TP/SL distance. **The `(waiting)` header has already been reverted by me directly and is back in the code. Do not touch it.** The waiting header stays `**Ticker direction — Venue (waiting)**`.

## Current code (bin/monitor.py, render_block, the `wait` branch)

```python
    else:  # wait
        lines.append("**%s %s — %s (waiting)**" % (ticker, direction, venue))
        if entry.get("wait_kind") == "price":
            lines.append("Trigger: %s" % entry.get("trigger"))
        else:
            lines.append("Limit: %s" % fmt_num(entry.get("limit")))
        now = entry.get("now_price")
        if entry.get("tp") is not None and now is not None:
            lines.append("TP: %s (%+.1f)"
                         % (fmt_num(entry["tp"]), signed_distance(now, entry["tp"])))
        elif entry.get("tp") is not None:
            lines.append("TP: %s" % fmt_num(entry["tp"]))
        if entry.get("exit") is not None:
            lines.append("Exit: %s" % entry["exit"])
```

The live (in-trade) branch renders `TP: 44 (+0.7)` and `SL: ... (+/-...)` with `signed_distance(now, level)`. **That branch is untouched.** Only the waiting branch changes.

## The change

In the waiting branch only, render TP as the plain level, never with the signed-distance parenthetical, even when `now_price` is available:

```
**XRPUSDT long — Bitunix (waiting)**
Trigger: 1d close above 0.94
TP: 0.98
```

If a waiting block renders an SL line anywhere in the code, apply the same rule (plain level, no distance). If no waiting SL line exists, do not add one; just make sure the rule covers the TP line and is stated in the skill so a future SL line follows it.

Do not change the live branch, the closed blocks, the skip blocks, or the error blocks. Do not change the `(waiting)` header. Do not change how `signed_distance` works; only where it is rendered.

## Skill codification (§4, ~/workspace/custom-skills/local-trading/SKILL.md)

Update the waiting-block description, which currently says "TP (signed distance, omit if none)": waiting blocks show the TP (and SL, if present) as the plain level, no signed distance. Add the rule in one line where the signed distance is defined: **the signed-distance parenthetical on TP/SL appears only in live (in-trade) blocks; waiting blocks show the plain level.** Keep the live-block description as-is (TP/SL with signed distances, positive = level above current price, negative = below).

## Verification (avoid regressions)

Run the checks and report the count with FAILURES: none. Do not tell the user it is done until these pass:

1. **Live dry-run, current shapes:** LTC live keeps `TP: 44 (+0.7)` (signed distance present). XRP waiting renders `TP: 0.98` with no parenthetical. Waiting header still `(waiting)`. No Status line in waiting blocks (that removal stands).
2. **Limit-entry waiting block:** if a test fixture or a live limit setup exists, its TP also renders plain, no distance. (ADA limit filled and closed, so use a mocked waiting limit entry if no live one exists.)
3. **Other block types unchanged:** a closed block, a skip block, and an error block render exactly as before (spot-check against the pre-change shapes; the closed block keeps Entry / Close / Realized, the skip block keeps Trigger / Target / Current / Reason, the error block keeps its shape).
4. **Determinism:** two identical dry-runs produce identical reports.
5. **No live orders, no setup files modified.** Use `--out-dir` for dry-runs so the live handoff/log are not clobbered.
6. **Skill:** read back the §4 waiting-block and signed-distance lines after the edit and confirm they state the rule.

## Files

- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/bin/monitor.py` (render_block, wait branch)
- `~/workspace/custom-skills/local-trading/SKILL.md` (§4)
