# ADR-0030: Published bodies carry anchor pairs; Discord indent survives
Date: 2026-12-20 · Status: accepted

## Context
Anchor pairs rendered in the monitor report (indented under
Trigger/Entry/Exit) and in journal Terms (parenthesized), but
published entry, exit, and digest bodies omitted them. The owner
asked Dec 20, 2026, 10:35 PM PT for the pair in the published
Discord/Telegram bodies too. Discord markdown collapses ordinary
leading spaces, so a stored indent alone would not survive there;
Telegram already renders any leading indent as a constant tab of
2 em spaces at send time.

## Decision
Published entry, exit, and digest bodies carry the anchor pair on
its own line indented under the condition, aligned under the
condition text: Trigger (line trigger), Entry (line limit), Exit
(line exit). Nomenclature is the monitor's: letter + sign from the
stored `anchor_kind` and slope, daily/weekly UTC bar dates with no
zone suffix, intraday stored UTC converted through the display
timezone config (PT by default). An unreadable pair is omitted,
never invented; the condition line stays. Bodies still carry no
venue, size, or P&L.

The stored outbox body keeps ordinary-space indent. At send time,
Discord renders any leading indent as a constant tab of 2 em
spaces (U+2003), matching Telegram's rendered tab, and an
indented anchor-pair line over 40 characters breaks before the
arrow with the same hanging indent on both channels. Wording and
bold markers are unchanged on Discord.

## Alternatives discarded
- Parenthesized pair on the condition line (journal Terms style):
  the owner picked the indented monitor shape for published bodies.
- Code block around the body: preserves spaces but changes the
  whole message's rendering and kills bold.
- Non-breaking spaces in the stored body: pollutes the journal
  message log and every other reader; rendering belongs at send
  time, as with Telegram (ADR-0020).

## Tradeoffs accepted
- Published bodies grow by up to two lines per setup; the digest
  grows per holding/waiting setup. Accepted for the anchor context.
- A stray indented line in any Discord body renders the 2 em tab;
  bodies are built by our own renderers, where indent means the
  anchor pair.

## Consequences
- Discord and Telegram published messages show the same condition
  lines and pairs as the monitor block.
- ADR-0020's "Discord is unchanged" consequence is superseded in
  this one respect; its Telegram decisions stand.
