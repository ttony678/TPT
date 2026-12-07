# TPT

Personal trading system: setups, deterministic execution, a read-only journal, and publishing to Discord and Telegram.

This README is the map. It is written so that any LLM assistant (Muse, Grok, Claude, or another) can understand the system and rebuild or mirror it on a different machine. It describes the system as deployed for the user, and the Mirroring section at the end maps each piece to what a friend needs to run their own copy.

## The short version

There are three layers, and the boundary between them is the setup file.

1. **The assistant (LLM) turns words into a setup file.** A trade idea stated in chat becomes one JSON file. That is the fuzzy work: asking for missing pieces, applying defaults, guarding against mistakes.
2. **Deterministic code executes the setup file.** A monitor script runs every 30 minutes, evaluates triggers and exits on candle closes, places orders, and writes a report. No LLM is in this loop.
3. **The journal only reads copies of what already happened.** It never writes, never touches a setup file, never calls an exchange.

If the assistant vanished, the monitor would keep trading the existing setups exactly as written. What would stop is new setups, decorations, and error triage.

## Principles

- **The setup file is the contract.** It is the pre-authorization for a trade. The monitor never asks the assistant whether to enter or exit; it reads the file and the candles.
- **Candle-close evaluation only.** Triggers and exits fire on closed bars, never on live prices.
- **The report format is frozen.** It changes only on the user's word, and any proposed change comes as at least three options to pick from.
- **The journal is read-only and public.** No login, no write paths, no secrets in the app. It is a mirror.
- **Secrets never live in this repo.** Exchange keys, webhook URLs, and bot tokens live in secure storage on the machines that use them.
- **Runtime state is gitignored.** Setup files, run logs, the outbox database, and credentials live on the deployment VM, never in this repo. A friend's copy starts with zero setups and creates their own.
- **Correctness first.** Speed and resilience are layered on top later.

## Components

### Setup files (source of truth for trades)

One JSON file per trade. Active setups live in the venue's `setups/` directory; finished ones move to `setups/completed/` and are never deleted.

A setup carries: `id`, `symbol`, `venue`, `direction` (long/short), `timeframe`, the entry (one of `line`, `limit_price`, `trigger_price`), `target` (TP), `stop` (SL, optional), `exit` (close-based exit, optional), `max_wait` (from the timeframe: 1W 2 months, 1D 2 weeks, 4H/1H/30m 2 days), `category` (`thesis` or `reps`), `review` (on closed setups only: direction right/wrong, exit too_tight/right/too_wide, optional note), and `images` (chart screenshots, filename only, sitting next to the setup file).

Key rules: at most one entry type per setup; a setup with no TP is normal trading, not an edge case; crypto triggers and exits evaluate on Bitunix spot closes, unless the setup declares `bar_source: "perp"` (used for XAGUSDT, which has no spot market); above-1h close triggers are Bitunix-only; position cap is 10 per venue; no daily loss limit and no automatic kill switch (manual only).

### Checkers (deterministic evaluation)

`check_setup.py` per venue (Bitunix, IBKR). Given a setup file, a checker fetches bars from the exchange and answers: did the trigger fire, did the exit fire? It prints one JSON object. It makes no decisions and holds no state beyond the setup's watermarks.

### Monitor (deterministic execution)

`monitor.py`, run by a cron every 30 minutes at :01 and :31. It checks venue connectivity first, runs the checkers as subprocesses, walks the state machine (watching, in trade, closed, expired), places entries and closes through the venue pipes, reconciles closes from the exchange's own history (close price and realized P&L come from the fill, never from a live price), archives finished setups, and writes two artifacts: a human report and a machine handoff (`hidden_files/last-run.json`) plus a run log.

The monitor also emits a heartbeat at the 20:01 run ("alive, N watching, M in trade"). When nothing is watching, nothing is in trade, and nothing is wrong, it stays silent.

### Skill (the rulebook)

`skill.md` is a document, not code. It states how the state machine works, what the report looks like, and how a setup gets created (the section 9 flow: one batched ask for the missing pieces, defaults do the work, a thesis-exit guard before writing a thesis setup). The code implements the skill; when the two disagree, the code is fixed to match the skill.

### Venue access (the pipes to the exchanges)

The monitor never talks to an exchange directly from the agent VM. It goes through thin pipes to a second machine (the signer host):

- **Bitunix (real money, no paper mode).** A signer script on the signer host signs requests with the exchange API keys. Position mode is HEDGE. TP/SL attach to the position by position ID. Close orders use the position side plus `tradeSide: CLOSE`.
- **IBKR (paper account).** A gateway on the signer host, reached over SSH. It needs a daily re-login from a desktop. Currently paused (an ignore flag the monitor reads at startup); the Bitunix side runs normally while it is set.

The agent VM reaches the signer host over SSH. An hourly guard restores the SSH config when a VM replacement wipes it, because the monitor depends on that path.

### Outbox (the publishing queue)

A SQLite database on the agent VM, two tables: `messages` (one row per publishable event: entry, exit, 8pm holdings digest, with the structured fields, the log-card reason, and the exact published text) and `deliveries` (one row per message per channel: status, sent time, error). The journal reads a mirror of this database; it never writes to it.

### Watcher, digest, publishers, sync (the journal-side jobs)

- **Watcher.** After each monitor run, reads `last-run.json` and inserts a row for each new entry or exit. Dedup by a UNIQUE constraint on (setup_id, kind) with INSERT OR IGNORE, so nothing is published twice and a re-run is safe. A --backfill mode inserts any missing rows from the setup files.
- **Digest.** At 20:00, inserts a holdings row only when positions are actually open. This is not the 20:01 heartbeat; the heartbeat stays in the monitor chat.
- **Publishers.** Discord (per-channel webhook, one POST) and Telegram (a BotFather bot added to a channel or group as admin, one POST), behind one interface so a channel can be added or removed as a config change. Each reads the outbox, posts, and records delivery state. There is no Retry button anywhere; a failed delivery is retried from chat.
- **Sync.** Copies the setup files, images, and an outbox mirror from the agent VM to the journal host. The journal shows a "synced at" time.

### Journal app (the read-only mirror)

A web app on the journal host, public URL, no login. Four tabs: Trades (active and closed, with "Never entered" for setups that never filled), Trade detail (terms, images, review, entry and exit events), Message log (the outbox: log cards with reason and realized P&L, published text, per-channel delivery state; no schema is shown), Stats (win rate and P&L by thesis vs reps). Read-only in every sense: no edit controls, no retry buttons, no write endpoints.

Decisions baked into the design: test trades (anything under $20 margin) are hidden, not counted; only the $20-margin trades are backfilled with categories and reviews; a scratch is |realized P&L| at or below $1, and that threshold is a setting, not a hardcoded number; entry and exit prices are shown, fees live elsewhere and are not in the journal's P&L; size and P&L do not go out in published messages, but they stay visible in the journal itself.

## What is deterministic, what is the assistant

Deterministic, no LLM in the loop: trigger and exit evaluation, missed-bar walks, watermark advancement, order placement and TP/SL attachment, close reconciliation from exchange history, state transitions, archiving, report rendering, the schedule, the heartbeat.

The assistant filling in gaps: turning words into setup files, asking for missing pieces, applying defaults, the thesis-exit guard, decorations (category and review tags, chart images with labels taken from the user's words, never invented), triaging when the monitor flags an error, designing the journal, drafting messages, and explaining the system.

The roles the assistant plays, kept separate: the Trade Assistant chat writes setups; the Trade Monitor chat only posts the monitor's output; the Trade Builder chat only does builds and system changes. A trade request arriving in the builder or monitor chat is never acted on there; the user is told to copy it into the Trade Assistant chat himself.

## Repo layout

- `README.md` — this map.
- `skill.md` — the trading rulebook (the single source of truth).
- `monitor/` — the deterministic monitor and its tests.
  - `monitor/monitor.py` — the monitor loop.
  - `monitor/tests/` — the unit tests.
  - `monitor/crons/` — the schedule definitions (monitor every 30 min, decorate reminder, ssh-config guard).
  - `monitor/hidden_files/` — runtime state (gitignored): run logs, the ignore-ibkr flag, the Bitunix defaults.
- `bitunix/` — the Bitunix venue: checker and signer.
  - `bitunix/check_setup.py`, `bitunix/bitunix.py`
  - `bitunix/setups/` — setup files (gitignored, runtime state).
- `ibkr/` — the IBKR venue: checker and gateway tickle.
  - `ibkr/check_setup.py`, `ibkr/tickle.py`
  - `ibkr/setups/` — setup files (gitignored).
- `docs/` — reference, journal design, and build history.
  - `docs/trading-skill-reference.md`
  - `docs/trading-journal-design-round1.md`, `docs/journal-mockup-b.html`
  - `docs/prompts/` — the build prompts, one per change.
- `journal/` — the read-only journal web app.
  - `journal/app.py` — the stdlib-only HTTP server (Trades, Trade detail, Messages, Stats, images).
  - `journal/render.py` — server-side views matching the Direction B mockup.
  - `journal/lib.py` — the shared trade helpers (leverage, margin, test-trade rule, outcome, message bodies).
  - `journal/store.py`, `journal/config.py` — data loading and settings.
  - `journal/tests/` — tests through the real HTTP server.
- `outbox/` — watcher, digest, publishers, sync.
  - `outbox/db.py` — the outbox SQLite schema (messages + deliveries).
  - `outbox/watcher.py` — reads the monitor handoff, inserts entry/exit rows (plus --backfill).
  - `outbox/digest.py` — the 20:00 holdings digest, only when positions are open.
  - `outbox/worker.py` — sends pending deliveries via the publishers.
  - `outbox/publishers.py` — Discord and Telegram behind one interface, off without credentials.
  - `outbox/sync.py` — copies setups, images, the Bitunix defaults, and the outbox mirror to the journal host.
  - `outbox/config.py` — paths and settings (env-overridable).
  - `outbox/crons/` — the schedule definitions for the agent VM.
  - `outbox/tests/` — tests for the outbox jobs.

Current state (Dec 6, 2026): the trading core is copied here from the author's local git repo, at repo paths (skill.md, monitor/, bitunix/, ibkr/, docs/) mapped from the live workspace layout, so it runs as-is for anyone who clones this repo into ~/workspace. The journal is built (Direction B, "Review desk"; `journal/` is a read-only stdlib-only web app, `outbox/` holds the watcher, digest, worker, publishers, and sync; 128 tests pass). The outbox jobs run on the agent VM; the journal host and public hostname are still to be settled before the first deploy, and the Discord/Telegram publishers stay off until credentials arrive.

## Mirroring this system (for a friend's assistant)

A friend who wants their own copy needs these, and nothing else:

1. **Their own VM, outside their LLM assistant.** A persistent machine that runs crons, holds the state (setup files, run logs, outbox), and survives while the assistant is not in a conversation. The assistant does not run the monitor; the VM does.
2. **A Bitunix account and API credentials.** Real money, no paper mode, HEDGE position mode. The credentials live on the signer host (which can be the same VM), never in the repo, never in chat. IBKR is out of scope for a mirror; ignore it.
3. **This repo.** It holds the journal, the outbox jobs, and (once published) the trading core and the skill. The skill is the rulebook the friend's assistant follows; the monitor and checkers are the deterministic code it runs.
4. **Their LLM assistant of choice.** Grok, Muse, Claude, or another. It plays the same roles described above: setup writer, glue, triage. It does not need to be the same assistant as anyone else's; the setup file is the shared contract, and any assistant that can write the JSON and run the scripts can operate the system.
5. **A scheduler.** Cron or the equivalent, running the monitor every 30 minutes and the digest at 20:00. The monitor is a script; the scheduler is what makes it a system.
6. **Publishing channels, if they want them.** A Discord webhook URL and/or a Telegram bot token plus chat ID, stored as secrets on their VM. Optional; the journal and the monitor work without them.

What a mirror does not need: access to the user's VM, the user's exchange accounts, the user's setup files, or the user's journal host. Each copy is fully separate. No one's assistant can touch another person's money or setups, because the credentials and the state live on that person's own VM.

## Secrets inventory

| Secret | Lives on | Used by |
|---|---|---|
| Bitunix API keys | signer host | the signer script |
| Discord webhook URL | agent VM | the Discord publisher |
| Telegram bot token and chat ID | agent VM | the Telegram publisher |
| GitHub token (assistant's) | secure credential store | pushing code and opening PRs |

None of these appear in this repo, in chat, or in logs. The journal app holds no secrets at all.

## What this system is not

- Not multi-user. Each deployment belongs to one person. Sharing execution with close friends (one assistant per friend, each with their own VM and credentials) is a future direction, not v1.
- Not a signal service. Published messages report what happened; they never recommend a trade.
- Not IBKR. The IBKR side exists in the core and is paused; a mirror ignores it.
- Not a place to edit trades. The journal is read-only; trades are managed in chat.
