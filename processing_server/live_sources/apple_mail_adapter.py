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
- **How much.** Every message, newest first. The first sync takes the
  ``FIRST_TRANCHE`` most recently changed messages, so a map of a
  200,000-message store exists after hours rather than days; every later
  sync that finds the dataset idle admits the next ``BACKFILL_TRANCHE``
  older ones, until the whole store is on the map. What is admitted is
  everything at or above a persisted mtime cutoff (``backfill.json`` in
  the state dir) — a cutoff, not a count, so mail that arrives never
  pushes an older message back out. ``mail_max_messages`` > 0 (dataset
  setting) is a hard cap instead: the N most recently changed, no
  backfill.
- **Permission.** macOS protects ``~/Library/Mail``: the app needs Full
  Disk Access. Without it the listing fails with EPERM — and ``os.walk``
  would silently yield nothing, which a sync would read as "every message
  was deleted". So unreadable is an ERROR here, never an empty store.

A message moved to another mailbox is a new path with the same content:
the diff engine relinks it (no re-embedding) and the delivery's metadata
carries the new mailbox.
"""

from __future__ import annotations

import contextlib
import json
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

DEFAULT_MAX_MESSAGES = 0     # 0 = every message (newest first, then backfill)
FIRST_TRANCHE = 25000        # the first sync: a map after hours, not days
BACKFILL_TRANCHE = 10000     # admitted per idle sync afterwards
_BACKFILL_NAME = "backfill.json"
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
        # Whether this sync may admit the next tranche of older mail. The
        # v2 sync sets it from the job table (``set_backfill_ready``): a
        # tranche is admitted only once the previous one has drained.
        self._backfill_ready = True
        self._listing: Optional[list] = None  # one walk per fetch
        self._hold_listing = False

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

    def set_backfill_ready(self, ready: bool) -> None:
        """Called by the v2 sync before the fetch: False while the dataset
        is still building or draining an earlier batch."""
        self._backfill_ready = bool(ready)

    async def fetch_changes(self, last_sync_token):
        with self._one_listing():
            self._advance_backfill()
            return await super().fetch_changes(last_sync_token)

    async def fetch_changes_v2(self, last_sync_token):
        with self._one_listing():
            self._advance_backfill()
            return await super().fetch_changes_v2(last_sync_token)

    def backfill_status(self) -> dict:
        """``{"admitted", "total", "complete"}`` for the sync result."""
        found = self._list_messages()
        cutoff = self._cutoff(found)
        admitted = len(found) if cutoff is None else sum(1 for m, _r in found if m >= cutoff)
        return {"admitted": admitted, "total": len(found), "complete": admitted >= len(found)}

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

    @contextlib.contextmanager
    def _one_listing(self):
        """The store is walked once for the calls inside this block (the
        backfill step, the diff and the full-state listing all need it)."""
        self._listing, self._hold_listing = None, True
        try:
            yield
        finally:
            self._listing, self._hold_listing = None, False

    def _list_messages(self) -> list[tuple[int, str]]:
        """Every message of the store as ``(mtime_ns, rel path)``."""
        if self._hold_listing and self._listing is not None:
            return self._listing
        from utils.emlx import MAILBOX_SUFFIX, MESSAGES_DIR, is_excluded_mailbox

        store = self._store()

        def _fail(err: OSError) -> None:
            # A subtree that cannot be listed must not read as "empty".
            if isinstance(err, PermissionError):
                raise RuntimeError(APPLE_MAIL_ACCESS_HELP) from err

        found: list[tuple[int, str]] = []
        for dirpath, dirnames, filenames in os.walk(store, onerror=_fail, followlinks=False):
            keep = []
            for d in dirnames:
                if d.startswith(".") or d in ("Attachments", "MailData"):
                    continue
                if os.path.islink(os.path.join(dirpath, d)):
                    continue  # never leave the store through a link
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
                if os.path.islink(full):
                    continue
                try:
                    mtime = os.stat(full).st_mtime_ns
                except OSError:
                    continue
                found.append((mtime, os.path.relpath(full, self.root)))
        if self._hold_listing:
            self._listing = found
        return found

    # ---- Backfill: newest first, then everything ----------------------

    @property
    def _backfill_path(self) -> str:
        return os.path.join(self._state_dir, _BACKFILL_NAME)

    def _read_backfill(self) -> Optional[dict]:
        try:
            with open(self._backfill_path) as f:
                data = json.load(f)
            return data if isinstance(data, dict) and "cutoff_ns" in data else None
        except (OSError, ValueError):
            return None

    def _write_backfill(self, cutoff_ns: int) -> None:
        os.makedirs(self._state_dir, exist_ok=True)
        tmp = self._backfill_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"cutoff_ns": int(cutoff_ns)}, f)
        os.replace(tmp, self._backfill_path)

    @staticmethod
    def _nth_newest(mtimes: list[int], n: int) -> int:
        """The cutoff admitting the ``n`` newest of ``mtimes`` (0 = all)."""
        if len(mtimes) <= n:
            return 0
        return sorted(mtimes, reverse=True)[n - 1]

    def _cutoff(self, found: list[tuple[int, str]]) -> Optional[int]:
        """The persisted mtime cutoff, created on first use. None when a
        hard cap (``mail_max_messages`` > 0) rules instead."""
        if self.max_messages:
            return None
        state = self._read_backfill()
        if state is not None:
            return int(state["cutoff_ns"])
        known = self._read_manifest()
        if known:
            # A map made before the backfill existed: it holds the newest N
            # of that day. Start from exactly that set, so nothing on the
            # map is retracted, and widen from there.
            held = [m for m, rel in found if rel in known]
            cutoff = min(held) if held else self._nth_newest([m for m, _r in found], FIRST_TRANCHE)
            if not any(m < cutoff for m, _r in found):
                cutoff = 0
        else:
            cutoff = self._nth_newest([m for m, _r in found], FIRST_TRANCHE)
        self._write_backfill(cutoff)
        return cutoff

    def _advance_backfill(self) -> None:
        """Admit the next tranche of older messages — once per sync, and
        only when the caller says the dataset is idle."""
        if self.max_messages:
            return
        found = self._list_messages()
        fresh = self._read_backfill() is None
        cutoff = self._cutoff(found)
        if fresh or not cutoff or not self._backfill_ready:
            return
        older = [m for m, _r in found if m < cutoff]
        if not older:
            self._write_backfill(0)
            return
        lowered = self._nth_newest(older, BACKFILL_TRANCHE)
        self._write_backfill(lowered)
        admitted = sum(1 for m in older if m >= lowered)
        logger.info(
            f"apple_mail[{self.dataset_id}]: backfill admits {admitted} older message(s); "
            f"{len(older) - admitted} still to come"
        )

    def _walk_processable(self) -> list[str]:
        found = self._list_messages()
        if self.max_messages:
            if len(found) > self.max_messages:
                dropped = len(found) - self.max_messages
                found = sorted(found, reverse=True)[: self.max_messages]
                logger.info(
                    f"apple_mail[{self.dataset_id}]: keeping the {self.max_messages} most "
                    f"recently changed messages ({dropped} older left out; mail_max_messages)"
                )
            return sorted(rel for _mtime, rel in found)
        cutoff = self._cutoff(found)
        return sorted(rel for mtime, rel in found if mtime >= cutoff)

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
            # The conversation's root Message-ID (shared/analysis/threads.py
            # groups by it; older items without it fall back to the subject).
            "thread_ref": mail.thread_ref,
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
