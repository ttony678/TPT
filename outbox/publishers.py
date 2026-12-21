"""Publishers: Discord and Telegram behind one interface.

Each publisher posts one message's exact body text to one channel and
returns nothing on success, raising PublisherError on failure. The body
is stored exactly as built; Discord sends the wording as-is (its markdown
renders the bold markers) with any leading indent rendered as a constant
tab of 2 em spaces so the anchor-pair indent survives markdown whitespace
collapsing (Dec 20, 2026), Telegram converts the same markers to HTML bold at
send time only (ADR-0020), wording unchanged. No size and no realized
P&L are ever in the body; the watcher builds the body that way.

Publishers stay OFF until credentials arrive. A publisher with no
credentials is not constructed (configured_channels() lists only the
channels that have credentials), so the worker simply has nothing to
send. Credentials come from the environment only, are never logged, and
are never in the repo.

Discord: one POST to a per-channel webhook URL.
Telegram: one POST to a BotFather bot's sendMessage, the bot added to a
channel or group as admin. The chat ID is the target channel or group.
Telegram sends parse_mode HTML with **...** converted to <b>...</b>
after escaping, so the frozen report renders bold instead of showing
literal markers (ADR-0020).
"""

import html
import json
import re
import urllib.error
import urllib.request

from outbox import config


class PublisherError(Exception):
    """A publish attempt failed (network, HTTP error, bad response)."""


class Publisher:
    """One channel. Subclasses implement send(body)."""

    channel = None

    def send(self, body):
        raise NotImplementedError


def _post_json(url, payload, timeout=30):
    """POST a JSON payload. Returns the parsed response, or raises
    PublisherError with the HTTP status and any error text."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json",
        "User-Agent": "tpt-outbox/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise PublisherError("HTTP %s: %s" % (e.code, detail))
    except (urllib.error.URLError, OSError) as e:
        raise PublisherError("network error: %s" % e)
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {"raw": raw}


class DiscordPublisher(Publisher):
    channel = "discord"

    def __init__(self, webhook_url):
        if not webhook_url:
            raise ValueError("Discord webhook URL is required")
        self.webhook_url = webhook_url

    def send(self, body):
        _post_json(self.webhook_url, {"content": discord_text(body)})


_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_LEADING_INDENT = re.compile(r"^[ \t]+", re.MULTILINE)
# An indented anchor-pair line (the pair under a Trigger/Exit
# condition) longer than this many characters, indent included,
# breaks before the arrow with a hanging indent at send time
# (owner, Dec 18, 2026, 10:26 PM PT): the intraday form
# "2026-12-17T12 -> 2026-12-18T08 L+ PST" wrapped mid-pair in the
# Telegram bubble. 40 keeps every daily pair on one line (the
# 9-space Trigger indent plus "2026-12-05 -> 2026-12-17 L+" is
# 36) and breaks every intraday pair (43+ with indent). Only
# indented anchor-pair lines break; any other long line, indented
# or not, is untouched.
_ANCHOR_LINE_MAX = 40
_ANCHOR_PAIR_LINE = re.compile(
    r"^([ \t]+)(\d{4}-\d{2}-\d{2}(?:T\d{2}(?::\d{2})?)?) -> "
    r"(\d{4}-\d{2}-\d{2}(?:T\d{2}(?::\d{2})?)?"
    r"(?: [HL]?[+-])?(?: [A-Z]{2,5}(?:/[A-Z]{2,5})?)?)$")


def _hang_anchor_line(line):
    """Break an over-long indented anchor-pair line before its
    arrow, continuation at the same indent. Anything else,
    including a long non-anchor line, returns unchanged."""
    if len(line) <= _ANCHOR_LINE_MAX:
        return line
    m = _ANCHOR_PAIR_LINE.match(line)
    if not m:
        return line
    indent, first, rest = m.groups()
    return "%s%s\n%s-> %s" % (indent, first, indent, rest)


def _hang_anchor_lines(body):
    return "\n".join(
        _hang_anchor_line(line) for line in body.split("\n"))


def discord_text(body):
    """Render a stored body for Discord markdown.

    Wording and bold markers stay exactly as stored. Any leading
    indent becomes a constant tab of 2 em spaces (U+2003),
    regardless of source depth, matching Telegram's rendered
    tab: Discord markdown collapses ordinary leading spaces, which
    would eat the anchor-pair indent under Trigger/Entry/Exit in
    published entry/exit/digest bodies (Dec 20, 2026, 10:35 PM
    PT). An indented anchor-pair line over _ANCHOR_LINE_MAX
    characters breaks before the arrow with the same hanging
    indent, as on Telegram, so an intraday pair never wraps
    mid-line; daily pairs stay one line and no other line breaks.
    """
    return _LEADING_INDENT.sub(
        lambda m: "\u2003" * 2, _hang_anchor_lines(body))


def telegram_html(body):
    """Render a stored body for Telegram HTML parse mode.

    Escape first, so &, <, > in the body can never become markup, then
    convert each non-empty **...** pair to <b>...</b>. An unmatched or
    empty marker has no pair and stays literal text. Any leading
    indent becomes a constant tab of 2 numeric em-space entities
    (&#8195;), regardless of the source indent depth: Telegram
    HTML supports only &lt; &gt; &amp; &quot; and numeric
    entities, so named entities are rejected, and it collapses
    ordinary leading whitespace, which ate the anchor-pair indent
    under the Trigger/Exit lines (Dec 18, 2026). The 9-space
    Trigger indent and the 6-space Exit indent both render the
    same 2 em spaces (owner, Dec 18, 2026, 11:17 PM PT: constant
    tab, superseding the 3 em constant tab and the proportional
    scaling from earlier that evening). An indented anchor-pair line over
    _ANCHOR_LINE_MAX characters breaks before the arrow with the
    same indent on the continuation (hanging indent, unchanged),
    so the pair never wraps mid-line in the bubble and the
    continuation also renders the constant 2 em; daily pairs
    stay on one line and no other line breaks. Wording is never
    altered; only the bold markers become tags and the indent is
    preserved as the constant tab.
    """
    rendered = _BOLD.sub(
        r"<b>\1</b>",
        html.escape(_hang_anchor_lines(body), quote=False))
    return _LEADING_INDENT.sub(
        lambda m: "&#8195;" * 2,
        rendered)


class TelegramPublisher(Publisher):
    channel = "telegram"

    def __init__(self, bot_token, chat_id):
        if not bot_token or not chat_id:
            raise ValueError("Telegram bot token and chat ID are required")
        self.bot_token = bot_token
        self.chat_id = chat_id

    def send(self, body):
        url = "https://api.telegram.org/bot%s/sendMessage" % self.bot_token
        resp = _post_json(url, {"chat_id": self.chat_id,
                                "text": telegram_html(body),
                                "parse_mode": "HTML"})
        if resp.get("ok") is False:
            raise PublisherError("Telegram error: %s" % resp.get("description"))


def configured_publishers():
    """Publishers that have credentials, keyed by channel. Empty when no
    credentials are configured (publishers stay OFF)."""
    out = {}
    if config.DISCORD_WEBHOOK_URL:
        out["discord"] = DiscordPublisher(config.DISCORD_WEBHOOK_URL)
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        out["telegram"] = TelegramPublisher(config.TELEGRAM_BOT_TOKEN,
                                            config.TELEGRAM_CHAT_ID)
    return out


def configured_channels():
    """Channel names that have credentials (and therefore get delivery rows)."""
    return sorted(configured_publishers().keys())
