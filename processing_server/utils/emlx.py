"""Apple Mail messages on disk (``.emlx``), read for the map (ADR-082).

Apple Mail keeps every message as its own file under
``~/Library/Mail/V<n>/``::

    V10/<account id>/<Mailbox>.mbox/[<Nested>.mbox/…]/<store id>/Data/[<digits>/…]/Messages/<n>.emlx

An ``.emlx`` file is three things in a row: a first line holding the byte
length of the message, the RFC 822 message of exactly that many bytes,
and a trailing XML property list with Mail's own state (``flags``,
``date-received``, …). ``<n>.partial.emlx`` is the same file for a message
whose attachments Mail stores beside it; the text body is still inside.
There is no Apple specification — this follows the format as community
tools and the digital-preservation registries document it, and reads
defensively: a file that does not fit is reported with a reason, never
raised.

What the map needs from a message, and nothing more: the mailbox it is
filed in (the directory names ending ``.mbox`` on its path — the tag a
person gave it by moving it there), subject, sender, recipients, date and
the text. Attachments are counted, not read.

Standard library only, so it is importable anywhere and testable with
hand-built files.
"""

from __future__ import annotations

import datetime
import email
import email.policy
import email.utils
import html
import os
import plistlib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import List, Optional, Tuple

#: Refuse to load a message file larger than this (attachments inline can
#: make one huge; the text we want is a sliver of it).
MAX_EMLX_BYTES = 64 * 1024 * 1024
#: Default cap on the text kept from one message.
DEFAULT_MAX_CHARS = 20000
# A subject is a title, a legend entry and a metadata value: one runaway
# header line (a megabyte of text is legal) must not become all three.
MAX_SUBJECT_CHARS = 300
# A Date header is whatever the sender's machine said. Outside this window
# it is a broken clock or spam (year 1970, 2000, 2099): one such message
# stretches the timeline over decades, so Mail's own receive time is used.
MIN_PLAUSIBLE_YEAR = 1980
MAX_FUTURE_DAYS = 2

MAILBOX_SUFFIX = ".mbox"
MESSAGES_DIR = "Messages"

#: Mailboxes that are not anyone's filing: left out unless asked for.
#: Matched case-insensitively against each mailbox name on the path.
DEFAULT_EXCLUDED_MAILBOXES = (
    "trash", "deleted messages", "deleted items", "bin",
    "junk", "junk e-mail", "junk email", "spam",
    "drafts", "outbox",
)

# ``flags`` bits of the trailing property list.
FLAG_READ = 1 << 0
FLAG_DELETED = 1 << 1
FLAG_ANSWERED = 1 << 2
FLAG_FLAGGED = 1 << 4
FLAG_DRAFT = 1 << 6
FLAG_FORWARDED = 1 << 8


@dataclass
class ParsedMail:
    subject: str = ""
    sender_name: str = ""
    sender_email: str = ""
    recipients: List[str] = field(default_factory=list)
    date: Optional[datetime.datetime] = None
    text: str = ""
    message_id: str = ""
    # The conversation's root Message-ID: the first id of ``References``,
    # else ``In-Reply-To``, else the message's own id (it starts a thread).
    thread_ref: str = ""
    attachments: int = 0
    flags: int = 0
    #: Set when the message could not be read; every other field is empty.
    reason: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.reason is None

    def flag(self, bit: int) -> bool:
        return bool(self.flags & bit)


# ── where a message is filed ─────────────────────────────────────────

def mailbox_path(rel_path: str) -> Tuple[str, ...]:
    """The mailbox names on a message's path, outermost first: every
    directory whose name ends ``.mbox`` (``Archive.mbox/projects.mbox`` →
    ``("Archive", "projects")``). The account and store directories between
    them are opaque ids and are not part of the name."""
    parts = rel_path.replace(os.sep, "/").split("/")
    return tuple(
        p[: -len(MAILBOX_SUFFIX)] for p in parts[:-1]
        if p.lower().endswith(MAILBOX_SUFFIX) and len(p) > len(MAILBOX_SUFFIX)
    )


def is_message_file(rel_path: str) -> bool:
    """True for ``…/Messages/<name>.emlx`` (``.partial.emlx`` included)."""
    parts = rel_path.replace(os.sep, "/").split("/")
    return (
        len(parts) >= 2
        and parts[-2] == MESSAGES_DIR
        and parts[-1].lower().endswith(".emlx")
        and not parts[-1].startswith(".")
    )


def is_excluded_mailbox(names: Tuple[str, ...], excluded=DEFAULT_EXCLUDED_MAILBOXES) -> bool:
    wanted = {e.lower() for e in excluded}
    return any(n.lower() in wanted for n in names)


# ── the file ─────────────────────────────────────────────────────────

def split_emlx(data: bytes) -> Tuple[Optional[bytes], dict, Optional[str]]:
    """``(message bytes, property list, None)`` or ``(None, {}, reason)``."""
    newline = data.find(b"\n")
    if newline <= 0:
        return None, {}, "not an emlx file (no length line)"
    try:
        length = int(data[:newline].strip())
    except ValueError:
        return None, {}, "not an emlx file (the first line is not a byte count)"
    start = newline + 1
    if length <= 0 or start + length > len(data):
        return None, {}, "truncated emlx file (the message is shorter than its declared length)"
    message = data[start:start + length]
    plist: dict = {}
    tail = data[start + length:]
    marker = tail.find(b"<?xml")
    if marker >= 0:
        try:
            loaded = plistlib.loads(tail[marker:])
            if isinstance(loaded, dict):
                plist = loaded
        except Exception:  # noqa: BLE001 — the plist is optional state
            plist = {}
    return message, plist, None


class _TextFromHtml(HTMLParser):
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table"}
    _SKIP = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag in self._BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def html_to_text(markup: str) -> str:
    parser = _TextFromHtml()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # noqa: BLE001 — malformed markup: fall back to tag stripping
        return html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return "".join(parser.out)


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").replace("\xa0", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# A reply's quoted original starts at one of these lines.
_REPLY_MARKERS = (
    re.compile(r"^On .{4,300}\bwrote:\s*$", re.IGNORECASE),
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE),
    re.compile(r"^_{10,}\s*$"),  # Outlook's rule above "From: … Sent: …"
)
_OUTLOOK_FROM = re.compile(r"^From:\s.+$", re.IGNORECASE)
_OUTLOOK_NEXT = re.compile(r"^(Sent|Date|To|Subject):\s", re.IGNORECASE)
_FORWARD_MARKER = re.compile(r"^(Begin forwarded message:|-{2,}\s*Forwarded message\s*-{2,})\s*$", re.IGNORECASE)


def strip_quoted_text(text: str) -> str:
    """Drop the earlier messages a reply carries below itself: everything
    from the first "On … wrote:" / "Original Message" marker (or an
    Outlook "From: / Sent:" header block) down, and ``>``-quoted lines.

    A FORWARD is kept whole — the forwarded message is what was sent —
    up to the first reply marker inside it. If stripping would leave
    nothing (a reply that is only its quote), the text is returned
    unchanged: an empty item helps no one."""
    lines = text.split("\n")
    kept: List[str] = []
    forwarded = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if _FORWARD_MARKER.match(stripped):
            forwarded = True
            kept.append(line)
            i += 1
            continue
        # "On <date>, <name> wrote:" is often wrapped over two lines.
        joined = stripped
        if stripped.lower().startswith("on ") and i + 1 < len(lines):
            joined = f"{stripped} {lines[i + 1].strip()}"
        if any(m.match(stripped) for m in _REPLY_MARKERS) or (
            joined != stripped and _REPLY_MARKERS[0].match(joined)
        ):
            break
        if (
            not forwarded
            and _OUTLOOK_FROM.match(stripped)
            and i + 1 < len(lines)
            and _OUTLOOK_NEXT.match(lines[i + 1].strip())
            and (not kept or not kept[-1].strip())
        ):
            break
        if stripped.startswith(">"):
            i += 1
            continue
        kept.append(line)
        i += 1
    result = _tidy("\n".join(kept))
    return result if result else _tidy(text)


_SUBJECT_PREFIX = re.compile(r"^\s*((re|fw|fwd|aw|wg|sv|tr)\s*(\[\d+\])?\s*:\s*)+", re.IGNORECASE)


def thread_subject(subject: str) -> str:
    """A subject without its reply / forward prefixes — the same value for
    every message of a conversation."""
    return _SUBJECT_PREFIX.sub("", subject or "").strip()


_MESSAGE_ID = re.compile(r"<([^<>\s]+)>")


def thread_root(references: str, in_reply_to: str, message_id: str) -> str:
    """The Message-ID a conversation starts from, as its headers tell it:
    ``References`` lists the thread oldest first, ``In-Reply-To`` names the
    parent when a client sent no ``References``, and a message with neither
    starts its own thread. Clipped: a header is whatever the sender wrote."""
    for header in (references, in_reply_to):
        found = _MESSAGE_ID.search(header or "")
        if found:
            return found.group(1)[:200]
    return (message_id or "").strip("<> ")[:200]


def _body_text(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:  # noqa: BLE001 — malformed MIME structure
        part = None
    if part is None:
        return ""
    try:
        content = part.get_content()
    except Exception:  # noqa: BLE001 — unknown charset, bad transfer encoding
        payload = part.get_payload(decode=True) or b""
        content = payload.decode("utf-8", errors="replace")
    if not isinstance(content, str):
        return ""
    if part.get_content_type() == "text/html":
        content = html_to_text(content)
    return content


def _date(msg, plist: dict) -> Optional[datetime.datetime]:
    raw = msg.get("Date")
    if raw:
        try:
            parsed = email.utils.parsedate_to_datetime(str(raw))
            if parsed is not None:
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=datetime.timezone.utc)
                if _plausible(parsed):
                    return parsed
        except (TypeError, ValueError, IndexError, OverflowError):
            pass
    received = plist.get("date-received")
    if isinstance(received, (int, float)) and received > 0:
        try:
            when = datetime.datetime.fromtimestamp(received, tz=datetime.timezone.utc)
            if _plausible(when):
                return when
        except (OverflowError, OSError, ValueError):
            pass
    return None


def _plausible(when: datetime.datetime) -> bool:
    """A date a message could really carry (see MIN_PLAUSIBLE_YEAR)."""
    try:
        latest = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            days=MAX_FUTURE_DAYS
        )
        return when.year >= MIN_PLAUSIBLE_YEAR and when <= latest
    except (OverflowError, ValueError, TypeError):
        return False


def parse_emlx_bytes(
    data: bytes, *, strip_quoted: bool = True, max_chars: int = DEFAULT_MAX_CHARS
) -> ParsedMail:
    """Parse one ``.emlx`` file's bytes. Never raises."""
    message, plist, reason = split_emlx(data)
    if message is None:
        return ParsedMail(reason=reason)
    try:
        msg = email.message_from_bytes(message, policy=email.policy.default)
    except Exception as exc:  # noqa: BLE001
        return ParsedMail(reason=f"unparseable message ({type(exc).__name__})")

    def _header(name: str) -> str:
        try:
            return _tidy(str(msg.get(name) or ""))
        except Exception:  # noqa: BLE001 — a header the policy cannot decode
            return ""

    sender_name, sender_email = email.utils.parseaddr(_header("From"))
    recipients = [
        addr for _name, addr in email.utils.getaddresses([_header("To"), _header("Cc")]) if addr
    ]
    text = _tidy(_body_text(msg))
    if strip_quoted and text:
        text = strip_quoted_text(text)
    if max_chars and len(text) > max_chars:
        cut = text.rfind(" ", int(max_chars * 0.98), max_chars)
        text = text[: cut if cut > 0 else max_chars].rstrip()
    try:
        attachments = sum(1 for _ in msg.iter_attachments())
    except Exception:  # noqa: BLE001 — not multipart / malformed
        attachments = 0
    flags = plist.get("flags")
    message_id = _header("Message-ID").strip("<> ")
    return ParsedMail(
        subject=_header("Subject")[:MAX_SUBJECT_CHARS].rstrip(),
        sender_name=sender_name.strip(),
        sender_email=sender_email.strip().lower(),
        recipients=recipients,
        date=_date(msg, plist),
        text=text,
        message_id=message_id,
        thread_ref=thread_root(_header("References"), _header("In-Reply-To"), message_id),
        attachments=attachments,
        flags=int(flags) if isinstance(flags, int) else 0,
    )


def parse_emlx(
    path: str, *, strip_quoted: bool = True, max_chars: int = DEFAULT_MAX_CHARS
) -> ParsedMail:
    """Parse the ``.emlx`` file at ``path``. Never raises."""
    try:
        size = os.path.getsize(path)
        if size > MAX_EMLX_BYTES:
            return ParsedMail(reason=f"message file is {size} bytes (> {MAX_EMLX_BYTES})")
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        return ParsedMail(reason=f"cannot read the message file ({exc})")
    return parse_emlx_bytes(data, strip_quoted=strip_quoted, max_chars=max_chars)
