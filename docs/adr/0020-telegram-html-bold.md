# ADR-0020: Telegram renders bold markers as HTML bold at send time
Date: 2026-12-14 · Status: accepted

## Context
ADR-0019 sent the monitor report to Telegram verbatim as plain text, so its markdown bold markers showed literally. The owner saw the first live feed post and picked, from three options presented (HTML bold, strip markers, keep verbatim), real bold rendering. The report format stays frozen; only its rendering on Telegram changes.

## Decision
`TelegramPublisher.send` converts the stored body at send time only: HTML-escape first, then each non-empty `**...**` pair becomes `<b>...</b>`, and the POST carries `parse_mode: HTML`. This applies to every Telegram message (monitor feed, entry, exit, digest). The stored outbox body is unchanged, Discord is unchanged, and wording is never altered. An unmatched or empty marker has no pair and stays literal text; escaping first means body text can never become markup.

## Alternatives discarded
- Strip the markers: loses the scannable state headers.
- Keep verbatim plain text: markers stay literal, the outcome the owner rejected after seeing it live.
- MarkdownV2 parse mode: its escaping rules cover many ordinary characters in prices and symbols; HTML needs only `&`, `<`, `>` escaped.

## Tradeoffs accepted
- A body containing a stray paired `**...**` renders bold on Telegram even if it was not a header; bodies are built by our own renderers, where paired markers are always headers.
- Telegram rejects malformed HTML with an error, which settles the delivery failed loudly like any send failure; escaping first keeps generated markup well-formed.

## Consequences
- Telegram reads like the chat report did: bold state headers, same wording.
- ADR-0019's plain-text consequence is superseded in this one respect; its feed, dedup, silence, and escalation decisions stand.
