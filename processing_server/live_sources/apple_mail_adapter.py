"""Apple Mail source adapter (ADR-082): a person's mail as a live map.

Reads the message store Apple Mail keeps on the Mac
(``~/Library/Mail/V<n>/``) through the same pull-mode contract as the
``folder`` source it extends — manifest diff, sync token, full-state
recovery, a state dir OUTSIDE the watched tree — so the v2 engine's
``source_sync`` job handles it unchanged. Strictly read-only: nothing is
ever written under ``~/Library/Mail``, and ``cleanup`` removes this
adapter's own state only.

What differs from a folder:

- **What is walked.** Only ``…/Messages/*.emlx`` files; attachment
  directories and Mail's own databases are never opened. Mailboxes that
  are nobody's filing (Trash, Junk, Drafts, …) are left out.
- **What an item is.** One message: subject + text, dated by its ``Date``
  header, tagged with the mailbox it is filed in (``group`` — the names of
  the ``.mbox`` directories on its path), with sender, recipients, thread
  and flags as metadata (``materialize_delivery``).
- **How much.** ``mail_max_messages`` (dataset setting; default
  ``DEFAULT_MAX_MESSAGES``, 0 = all) keeps the most recently changed N
  messages, so a first map of a 200,000-message store finishes.
- **Permission.** macOS protects ``~/Library/Mail``: the app needs Full
  Disk Access. Without it the listing fails with EPERM — and ``os.walk``
  would silently yield nothing, which a sync would read as "every message
  was deleted". So unreadable is an ERROR here, never an empty store.

A message moved to another mailbox is a new path with the same content:
the diff engine relinks it (no re-embedding) and the delivery's metadata
carries the new mailbox.
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from shared.live_sources import (
    APPLE_MAIL_ACCESS_HELP,
    apple_mail_store,
    resolve_local_folder,
)
from shared.utils.logging import get_logger

from .folder_adapter import FolderSourceAdapter

logger = get_logger()

DEFAULT_MAX_MESSAGES = 25000
MAIL_MIME = "message/rfc822"

SKIP_MAIL_UNREADABLE = "message could not be read"
SKIP_MAIL_EMPTY = "message without subject or text"
SKIP_MAIL_DELETED = "deleted or draft message"


class AppleMailSourceAdapter(FolderSourceAdapter):
    source_type = "apple_mail"

    def __init__(
        self,
        dataset_id: int,
        source_url: str,
        max_messages: Optional[int] = None,
        strip_quoted: bool = True,
        is_processable: Optional[Callable] = None,
    ) -> None:
        super().__init__(dataset_id, source_url, is_processable=None)
        self.max_messages = DEFAULT_MAX_MESSAGES if max_messages is None else int(max_messages)
        self.strip_quoted = bool(strip_quoted)

    @classmethod
    def from_dataset(cls, dataset, **overrides) -> "AppleMailSourceAdapter":
        settings = dataset.settings or {}
        strip = settings.get("mail_strip_quoted")
        return cls(
            dataset_id=dataset.id,
            source_url=overrides.get("source_url", dataset.source_url),
            max_messages=settings.get("mail_max_messages"),
            strip_quoted=True if strip is None else bool(strip),
        )

    # ---- LiveSourceAdapter --------------------------------------------

    async def ensure_ready(self) -> str:
        self._store()  # raises with the Full Disk Access message when unreadable
        os.makedirs(self._state_dir, exist_ok=True)
        return self.root

    def link_for(self, item_id: str) -> Optional[str]:
        # An .emlx file opens in Apple Mail (and can be revealed in Finder).
        return f"file://{item_id}"

    # ---- Internals ----------------------------------------------------

    def _store(self) -> str:
        """The readable ``V<n>`` directory, or RuntimeError saying why not."""
        try:
            return apple_mail_store(self.root)
        except PermissionError as exc:
            raise RuntimeError(APPLE_MAIL_ACCESS_HELP) from exc
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise RuntimeError(str(exc)) from exc

    def _walk_processable(self) -> list[str]:
        from utils.emlx import MAILBOX_SUFFIX, MESSAGES_DIR, is_excluded_mailbox

        store = self._store()

        def _fail(err: OSError) -> None:
            # A subtree that cannot be listed must not read as "empty".
            if isinstance(err, PermissionError):
                raise RuntimeError(APPLE_MAIL_ACCESS_HELP) from err

        found: list[tuple[int, str]] = []
        for dirpath, dirnames, filenames in os.walk(store, onerror=_fail):
            keep = []
            for d in dirnames:
                if d.startswith(".") or d in ("Attachments", "MailData"):
                    continue
                if d.lower().endswith(MAILBOX_SUFFIX) and is_excluded_mailbox(
                    (d[: -len(MAILBOX_SUFFIX)],)
                ):
                    continue
                keep.append(d)
            dirnames[:] = keep
            if os.path.basename(dirpath) != MESSAGES_DIR:
                continue
            for fname in filenames:
                if fname.startswith(".") or not fname.lower().endswith(".emlx"):
                    continue
                full = os.path.join(dirpath, fname)
                try:
                    mtime = os.stat(full).st_mtime_ns
                except OSError:
                    continue
                found.append((mtime, os.path.relpath(full, self.root)))
        if self.max_messages and len(found) > self.max_messages:
            found.sort(reverse=True)
            dropped = len(found) - self.max_messages
            found = found[: self.max_messages]
            logger.info(
                f"apple_mail[{self.dataset_id}]: keeping the {self.max_messages} most "
                f"recently changed messages ({dropped} older left out; mail_max_messages)"
            )
        return sorted(rel for _mtime, rel in found)

    def materialize_delivery(self, identifier: str, native_id: str, note_skip: Callable[[str], None]):
        """One message as an ``ItemDelivery`` (the hook ``ingest_v2`` calls
        instead of its file reader), or None with the reason noted."""
        from shared.ingest import ItemDelivery
        from utils.emlx import (
            FLAG_ANSWERED, FLAG_DELETED, FLAG_DRAFT, FLAG_FLAGGED, FLAG_FORWARDED,
            FLAG_READ, mailbox_path, parse_emlx, thread_subject,
        )

        mail = parse_emlx(identifier, strip_quoted=self.strip_quoted)
        if not mail.ok:
            logger.info(f"apple_mail[{self.dataset_id}]: {native_id} skipped: {mail.reason}")
            note_skip(SKIP_MAIL_UNREADABLE)
            return None
        if mail.flag(FLAG_DELETED) or mail.flag(FLAG_DRAFT):
            note_skip(SKIP_MAIL_DELETED)
            return None
        subject = mail.subject.strip()
        if not subject and not mail.text.strip():
            note_skip(SKIP_MAIL_EMPTY)
            return None

        boxes = mailbox_path(native_id)
        mailbox = "/".join(boxes) or "(no mailbox)"
        sender = mail.sender_name or mail.sender_email
        domain = mail.sender_email.rsplit("@", 1)[-1] if "@" in mail.sender_email else ""

        def _yes(bit: int) -> str:
            return "yes" if mail.flag(bit) else "no"

        metadata = {
            # The tag: the mailbox the message is filed in. `group` is what
            # the legend colours by; `mailbox` keeps the full nested name.
            "group": boxes[-1] if boxes else "(no mailbox)",
            "mailbox": mailbox,
            "sender": sender,
            "sender_email": mail.sender_email,
            "sender_domain": domain,
            "recipients": ", ".join(mail.recipients[:5]),
            "recipient_count": len(mail.recipients),
            "subject": subject,
            "thread": thread_subject(subject),
            "attachments": mail.attachments,
            "read": _yes(FLAG_READ),
            "flagged": _yes(FLAG_FLAGGED),
            "replied": _yes(FLAG_ANSWERED),
            "forwarded": _yes(FLAG_FORWARDED),
        }
        metadata = {k: v for k, v in metadata.items() if v not in (None, "")}

        event_date = mail.date
        if event_date is None:
            try:
                import datetime

                event_date = datetime.datetime.fromtimestamp(os.path.getmtime(identifier))
            except OSError:
                event_date = None

        text = f"{subject}\n\n{mail.text}".strip() if mail.text else subject
        return ItemDelivery(
            native_id=native_id,
            text=text,
            title=subject or "(no subject)",
            link=self.link_for(identifier),
            event_date=event_date,
            metadata=metadata,
            mime=MAIL_MIME,
        )
