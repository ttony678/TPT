# Build prompt: trade categories (thesis vs reps) + close review tags

## Context
The user, Dec 3, 2026: his BTC shorts (Nov 29 and Nov 30) had the direction right but the close conditions too tight. The exits fired on chop (4h close above 59,500; 1d close above the entry line) while the structural level that would have proved him wrong, 61,984 / the FVG top, never got closed above. Both TPs (57,750 and 55,300) would have filled on the Dec 3 dump to ~52.6k. His diagnosis: the trades were thesis trades given reps-trade exits. Decision (Dec 3, 16:20 PT): categorize trades BOTH ways, intent at creation and review tags at close. A nightly reminder cron (id `trading-decorate-reminder`, already created by the Trader agent) asks him to decorate anything missing tags; that cron is NOT part of this build, do not create another one.

## Schema changes (setup files, JSON, sorted keys)
1. `category`: string, `"thesis"` | `"reps"`, on every setup file.
   - thesis: the user believes the direction. Exit must be structural invalidation: the level that proves the thesis wrong. The user's structural levels are subjective, his eye, not a formula: an FVG top, the open of a large-bodied bar, or an area that has wicked off at similar prices each time (e.g. 61,984 / the FVG top for those BTC shorts). Wide by design.
   - reps: testing the system / building patience. Tight close-based exit, fast resolution.
2. `review`: object on closed setups only: `{"direction": "right"|"wrong", "exit": "too_tight"|"right"|"too_wide", "note": optional string}`. Written by the Trader agent from the user's words in chat, never by the monitor.

## Behavior
1. Creation flow (skill §9): ask for the category in the same batched message as the other missing pieces. Never default it silently; if the user doesn't state it, ask. State the category in the confirmation.
2. Creation-time guard (the actual fix for the BTC mistake): when category is thesis, sanity-check the exit against the structural levels the user has named for this trade (FVG, large-bodied-bar open, wick-rejection cluster). The guard checks against levels he names, it never invents levels from a formula. If the exit sits inside the chop zone well below the invalidation level (e.g. a 59,500 exit when the FVG top is 61,984), flag it to the user before writing the file: "this exit is tighter than the thesis invalidation at X, want the wider one?" One question, then proceed on his word.
3. Checker validation: accept both new fields; reject a category outside thesis|reps and review values outside the enums. Missing category on old files is fine (uncategorized, no error); missing review on closed files is fine.
4. Report format (skill §4): show the category in live and waiting blocks, as a suffix in the header, e.g. `**XAGUSDT short — Bitunix, 50x (thesis)**`. In closed blocks, show the review tags once present, e.g. `Review: direction right, exit too tight`. Keep everything else in the format exactly as is.
5. Skill + reference doc: §1 schema, §9 creation flow + the thesis-exit guard, §4 report format. Reference doc gets a "Trade categories" section with the BTC shorts as the motivating example.

## Guardrail update (chat split, Dec 3, 16:33 PT)
- Trades are set up and placed ONLY from the Trade Assistant chat. The Trade Builder and Trade Monitor chats never create setups or place trades. If a trade request arrives in either, that chat's agent redirects the user to copy-paste it into the Trade Assistant chat himself and takes no other action. Do not auto-forward trade requests between chats.
- Update the skill's §9 guardrail and every "Trader chat" reference to the new names: Trade Assistant chat (setups, decorations, analysis), Trade Builder chat (builds only), Trade Monitor chat (reporting feed only). The monitor's own execution of existing setups' pre-authorized entries/closes is unchanged and is not a new trade.

## Tests
New tests: category validation (good/bad values), review validation, creation guard flagging a tight thesis exit, report rendering of the category suffix and review line. Run the full suite; all tests must pass (currently 125).

## Verification
Dry-run the monitor with --out-dir on a fixture setup carrying category thesis and one carrying a review, and confirm the report renders as specified. Do not touch live setup files or the ignore-ibkr flag. No trades, no orders.
