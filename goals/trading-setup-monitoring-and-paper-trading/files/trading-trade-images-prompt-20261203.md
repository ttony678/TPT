# Build prompt: images associated with trades

## Context
The user approved Dec 3, 2026, 22:08 PT. Trades should be able to carry associated images (chart screenshots). Motivating case: the XAG short (Dec 3, -31.11) whose review references a 4h FVG screenshot the user sent in chat; the XRP short's breakout-candle retrace is the same kind of record. The schema and filesystem were proposed by the Trader agent and the user picked the next-to-the-setup home.

## Schema (setup files, JSON, sorted keys)
Top-level `images` list on the setup file. Each entry:
```json
"images": [
  {
    "file": "xag-short-20261202-review-4h-fvg.jpg",
    "role": "review",
    "label": "4h FVG that failed, price went straight over it",
    "added_at": "2026-12-03T21:46:39-08:00"
  }
]
```
- `file`: the filename only, resolved next to the setup file itself (active folder while watching/in trade, `completed/` after archiving).
- `role`: one of `creation` | `entry` | `close` | `review`. A trade can carry several images with different roles.
- `label`: free text, the user's words for what the image shows. Never invented by the agent.
- `added_at`: full ISO-8601 timestamp of when the image was attached.
- Missing `images` on old files is fine (no images, no error).

## Filesystem
- An image sits next to its setup file, named `<setup-id>-<role>-<short-label>.<ext>` (e.g. `xag-short-20261202-review-4h-fvg.jpg`). The id prefix makes one trade's files sort together in a folder listing.
- When the monitor archives a setup to `completed/`, it moves the image files listed in the setup's `images` with it, so the trade record stays self-contained. If a listed image file is missing at archive time, archive the JSON anyway and note the missing file in the run log; never fail or block the close over it.
- The monitor's setup discovery globs `*.json`, so `.jpg` files next to setups are ignored by it. Confirm no change is needed there.

## Checker validation
Both checkers (Bitunix and IBKR `check_setup.py`) accept the `images` field and reject a bad shape or a role outside the enum, in the same style as `validate_category_review`. Missing field is fine. No file-exists check in the checkers: a missing file must not spam the monitor every 30 minutes.

## Skill + reference doc
- Skill `~/workspace/custom-skills/local-trading/SKILL.md` §1: add the `images` row to the schema table (keys sort alphabetically, so it sits between `id` and `instrument_class`).
- Skill §9: how images get attached. The user sends a photo in the Trade Assistant chat; the Trader agent saves it next to the setup file with the naming convention and adds the entry, using the user's words for the label. Never invents a label.
- Reference doc `files/trading-skill-reference.md`: add a short "Trade images" section with the XAG case as the example.
- Standing rule (Dec 3, 21:51 PT): no change to the periodic monitoring message. Images never render in the monitor report.

## Tests
New tests: `images` validation (good values, bad shape, bad role), and the archive move (listed image moves with the setup to `completed/`; a missing listed image does not block the archive). Run the full suite; all tests must pass. Report the new total (currently 158).

## Verification
Dry-run the monitor with `--out-dir` on a fixture setup carrying an image, drive it to archive, and confirm the image lands in `completed/` next to the JSON. Do not touch live setup files or the ignore-ibkr flag. No trades, no orders.

Note: the existing XAG chart at `goals/trading-setup-monitoring-and-paper-trading/files/xag-short-20261202-4h-fvg.jpg` will be attached by the Trader agent after this build lands (move it to `custom.bitunix/setups/completed/xag-short-20261202-review-4h-fvg.jpg` and add the `images` entry to the XAG setup file). That migration is NOT part of this build.

Source file: ~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-trade-images-prompt-20261203.md
