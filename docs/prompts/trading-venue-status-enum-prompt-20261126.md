# Build prompt: venue status enum in the health line

The user, Nov 26 09:09, on the health line: "Health line is enough. Let's just use an enum. Ok/paused/crashed/stale/ any others?"

## The complete list

The code (`VenueStatus` in `bin/monitor.py`, status field + `label()`) has four statuses. The user's enum has five, because `down` splits in two (Nov 26 09:13):

- `ok` → ok (venue reachable, bar feed fresh)
- `paused` → paused (ignore-ibkr flag set, intentional, not a failure)
- `down` → SPLIT into two (Nov 26 09:13: "Can't reach is different from session auth dropping"):
  - Unreachable (connection-level failure: timeout, refused, DNS, no response) → `offline`
  - HTTP 401, session expired → `expired`
  - Other HTTP errors (e.g. 500, the server responded but errored) → `offline` (the API is not usable). Only the 401 gets its own word.
- `blind` → stale (API reachable but the bar feed is stale: newest closed bar more than one interval old)

## Change

Rename the health-line labels to the enum words, lowercase to match the existing `ok` / `paused` casing:

- `DOWN since <time>` → `offline since <time>` (unreachable) or `expired since <time>` (401, session expired)
- `blind <duration>` → `stale <duration>`
- `ok` and `paused` unchanged.

The connectivity check must distinguish the two: a 401 response means the venue is reachable but the session expired (`expired`); a connection-level failure (timeout, refused, DNS, no response) means `offline`. Keep the suffix (the since-time / duration). The "how long" is the actionable part: `expired since 4:21 PM` tells the user how long the session has been dead, `offline since 4:21 PM` tells him how long it has been unreachable. If he wants the bare word with no suffix, that is a one-line follow-up.

## Touch points

- `VenueStatus.label()` in `bin/monitor.py` (the health-line rendering).
- The machine-readable `VenueStatus:` run-log line and the regex that parses it back on the next run (around line 486-500, matches `(ok|DOWN|blind|PAUSED)`). The log line is how the next run carries the down/blind "since" time forward. Update the log format and the parser consistently so a venue that goes down keeps its original "since" time on the next run. Do not break the carry-forward.
- Skill §4 health-line status values (currently `ok`, `DOWN since <time>`, `blind <duration>`, `paused`): update to the enum words with the same suffixes.

## Verification

- Mocked scenarios for each status: ok, paused, crashed (with since-time), stale (with duration). Health line reads the enum word in each.
- Log carry-forward: a venue that goes down keeps its original "since" time on the next run (the renamed log line parses back correctly). Same for stale duration.
- Regression: the 08:31 and 09:01 shapes still render (Bar, LIVE/WAIT, no Events).
- Determinism, dry-run clean, no live orders, no live setup files modified. Use `--out-dir` for dry-runs.
- Report back with the verification log and the skill diff summary.
