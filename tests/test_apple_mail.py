"""Apple Mail as a live source (ADR-082), without a database.

- ``utils/emlx.py``: the ``.emlx`` container (length line, message,
  trailing property list), plain / HTML / multipart bodies, headers,
  dates, flags, attachments counted and never read, quoted-reply
  stripping, and that a malformed file comes back with a reason;
- the mailbox tag: the ``.mbox`` directory names on a message's path;
- ``AppleMailSourceAdapter``: what it walks (only ``Messages/*.emlx``,
  never Trash / Junk / Drafts / attachments), the newest-N cap, the
  delivery it builds, and that an unreadable store is an ERROR, never an
  empty one;
- ``shared.live_sources.apple_mail_store`` and the gating / routing of
  the ``mail`` door (filescape desktop only).

Every message here is synthetic. The Postgres-backed end (sync, a message
moved between mailboxes, a read flag changing) is in
``tests/test_redesign_p2_doors.py``.
"""

import asyncio
import os
import plistlib
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
PS_DIR = os.path.join(ROOT, "processing_server")
if PS_DIR not in sys.path:
    sys.path.insert(0, PS_DIR)


# ── synthetic store ──────────────────────────────────────────────────

def emlx_bytes(message: str, flags: int = 1, received: int = 1790000000, plist: bool = True) -> bytes:
    body = message.replace("\n", "\r\n").encode("utf-8")
    out = str(len(body)).encode() + b"\n" + body
    if plist:
        out += plistlib.dumps({"flags": flags, "date-received": received, "conversation-id": 7})
    return out


def message(
    subject="Quarterly planning",
    sender="Ada Example <ada@example.org>",
    to="team@example.org",
    date="Mon, 16 Nov 2026 09:30:00 -0500",
    body="Let us plan the next quarter.",
    extra_headers="",
):
    return (
        f"From: {sender}\nTo: {to}\nSubject: {subject}\nDate: {date}\n"
        f"Message-ID: <abc-123@example.org>\n{extra_headers}"
        f"Content-Type: text/plain; charset=utf-8\n\n{body}\n"
    )


ACCOUNT = "11111111-2222-4333-8444-555555555555"
STORE_ID = "9A1B2C3D-0000-4000-8000-ABCDEFABCDEF"


def put(root, mailbox_dirs, name, data, digits=()):
    """Write ``data`` at V10/<account>/<mailboxes…>/<store>/Data/<digits…>/Messages/<name>."""
    parts = [str(root), "V10", ACCOUNT, *[f"{m}.mbox" for m in mailbox_dirs], STORE_ID, "Data", *digits, "Messages"]
    directory = os.path.join(*parts)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


@pytest.fixture()
def emlx():
    from utils import emlx as module

    return module


# ── the container and the message ────────────────────────────────────

def test_a_plain_message_is_read_with_its_headers_date_and_flags(emlx):
    mail = emlx.parse_emlx_bytes(emlx_bytes(message(), flags=emlx.FLAG_READ | emlx.FLAG_FLAGGED))
    assert mail.ok
    assert mail.subject == "Quarterly planning"
    assert (mail.sender_name, mail.sender_email) == ("Ada Example", "ada@example.org")
    assert mail.recipients == ["team@example.org"]
    assert mail.text == "Let us plan the next quarter."
    assert mail.message_id == "abc-123@example.org"
    assert mail.date.isoformat() == "2026-11-16T09:30:00-05:00"
    assert mail.flag(emlx.FLAG_READ) and mail.flag(emlx.FLAG_FLAGGED)
    assert not mail.flag(emlx.FLAG_ANSWERED) and mail.attachments == 0


def test_the_trailing_plist_is_optional_and_never_part_of_the_text(emlx):
    mail = emlx.parse_emlx_bytes(emlx_bytes(message(), plist=False))
    assert mail.ok and mail.flags == 0 and mail.text == "Let us plan the next quarter."
    with_plist = emlx.parse_emlx_bytes(emlx_bytes(message()))
    assert "plist" not in with_plist.text and "date-received" not in with_plist.text


def test_a_message_without_a_date_header_uses_the_received_time(emlx):
    raw = message().replace("Date: Mon, 16 Nov 2026 09:30:00 -0500\n", "")
    mail = emlx.parse_emlx_bytes(emlx_bytes(raw, received=1790000000))
    assert mail.date is not None and int(mail.date.timestamp()) == 1790000000


def test_html_only_mail_becomes_text_without_markup_or_styles(emlx):
    raw = (
        "From: news@example.org\nTo: you@example.org\nSubject: Hello\n"
        "Content-Type: text/html; charset=utf-8\n\n"
        "<html><head><style>p{color:red}</style></head><body>"
        "<p>First &amp; foremost</p><div>Second line</div><script>x()</script></body></html>\n"
    )
    mail = emlx.parse_emlx_bytes(emlx_bytes(raw))
    assert mail.text == "First & foremost\n\nSecond line"


def test_multipart_prefers_plain_text_and_counts_attachments_without_reading_them(emlx):
    raw = (
        "From: ada@example.org\nTo: bob@example.org, Carol <carol@example.org>\nCc: dan@example.org\n"
        "Subject: =?utf-8?q?R=C3=A9sum=C3=A9?=\nMIME-Version: 1.0\n"
        'Content-Type: multipart/mixed; boundary="B"\n\n'
        '--B\nContent-Type: multipart/alternative; boundary="A"\n\n'
        "--A\nContent-Type: text/plain; charset=utf-8\n\nThe plain part.\n"
        "--A\nContent-Type: text/html; charset=utf-8\n\n<p>The html part.</p>\n--A--\n"
        '--B\nContent-Type: application/pdf; name="secret.pdf"\n'
        'Content-Disposition: attachment; filename="secret.pdf"\n'
        "Content-Transfer-Encoding: base64\n\nQVRUQUNITUVOVC1CWVRFUw==\n--B--\n"
    )
    mail = emlx.parse_emlx_bytes(emlx_bytes(raw))
    assert mail.subject == "Résumé"
    assert mail.text == "The plain part."
    assert mail.attachments == 1 and "ATTACHMENT" not in mail.text
    assert mail.recipients == ["bob@example.org", "carol@example.org", "dan@example.org"]


@pytest.mark.parametrize(
    "data, expect",
    [
        (b"", "no length line"),
        (b"not a number\nFrom: x\n\nbody", "not a byte count"),
        (b"99999\nFrom: x\n\nshort", "truncated"),
        (b"0\n", "truncated"),
    ],
)
def test_a_malformed_file_is_a_reason_not_an_exception(emlx, data, expect):
    mail = emlx.parse_emlx_bytes(data)
    assert not mail.ok and expect in mail.reason and mail.text == ""


def test_an_unreadable_path_is_a_reason(emlx, tmp_path):
    mail = emlx.parse_emlx(str(tmp_path / "missing.emlx"))
    assert not mail.ok and "cannot read" in mail.reason


def test_long_bodies_are_clipped(emlx):
    mail = emlx.parse_emlx_bytes(emlx_bytes(message(body="word " * 10000)), max_chars=500)
    assert len(mail.text) <= 500 and mail.text.endswith("word")


# ── quoted originals ─────────────────────────────────────────────────

def test_a_reply_keeps_what_was_written_and_drops_the_quoted_original(emlx):
    body = (
        "Agreed, let us do that.\n\nThanks\n\n"
        "On Nov 16, 2026, at 9:30 AM, Ada Example <ada@example.org> wrote:\n\n"
        "> The earlier message.\n> More of it.\n"
    )
    assert emlx.strip_quoted_text(body) == "Agreed, let us do that.\n\nThanks"
    # The marker is often wrapped over two lines.
    wrapped = "Yes.\n\nOn Mon, Nov 16, 2026 at 9:30 AM Ada Example\n<ada@example.org> wrote:\n> old\n"
    assert emlx.strip_quoted_text(wrapped) == "Yes."
    outlook = "Sounds good.\n\nFrom: Ada Example\nSent: Monday\nTo: Bob\nSubject: Plan\n\nold text\n"
    assert emlx.strip_quoted_text(outlook) == "Sounds good."
    original = "Fine.\n\n-----Original Message-----\nFrom: Ada\nold\n"
    assert emlx.strip_quoted_text(original) == "Fine."


def test_inline_quotes_are_dropped_and_a_forward_is_kept(emlx):
    inline = "> a question?\nAn answer.\n> another?\nAnother answer.\n"
    assert emlx.strip_quoted_text(inline) == "An answer.\nAnother answer."
    forward = (
        "See below.\n\nBegin forwarded message:\n\nFrom: Ada Example\nSubject: Plan\nDate: today\n\n"
        "The forwarded text matters.\n\nOn Nov 15, 2026, Bob wrote:\n> older still\n"
    )
    kept = emlx.strip_quoted_text(forward)
    assert "The forwarded text matters." in kept and "older still" not in kept


def test_a_reply_that_is_only_its_quote_keeps_its_text(emlx):
    only = "On Nov 16, 2026, Ada wrote:\n> everything\n"
    assert emlx.strip_quoted_text(only) == only.strip()


def test_parse_can_keep_the_quotes(emlx):
    body = "Reply.\n\nOn Nov 16, 2026, Ada wrote:\n> original\n"
    assert emlx.parse_emlx_bytes(emlx_bytes(message(body=body))).text == "Reply."
    assert "original" in emlx.parse_emlx_bytes(emlx_bytes(message(body=body)), strip_quoted=False).text


def test_thread_subject_drops_reply_and_forward_prefixes(emlx):
    assert emlx.thread_subject("Re: Fwd: RE: Status update") == "Status update"
    assert emlx.thread_subject("AW: Re[2]: Termin") == "Termin"
    assert emlx.thread_subject("Regarding the plan") == "Regarding the plan"
    assert emlx.thread_subject("") == ""


# ── the mailbox tag ──────────────────────────────────────────────────

def test_the_mailbox_is_the_mbox_names_on_the_path_not_the_ids(emlx):
    rel = f"V10/{ACCOUNT}/Archive.mbox/projects.mbox/{STORE_ID}/Data/1/2/Messages/12045.emlx"
    assert emlx.mailbox_path(rel) == ("Archive", "projects")
    assert emlx.mailbox_path(f"V10/{ACCOUNT}/INBOX.mbox/{STORE_ID}/Data/Messages/1.emlx") == ("INBOX",)
    assert emlx.mailbox_path(f"V10/{ACCOUNT}/{STORE_ID}/Data/Messages/1.emlx") == ()
    assert emlx.is_message_file(rel)
    assert emlx.is_message_file(rel.replace(".emlx", ".partial.emlx"))
    assert not emlx.is_message_file(f"V10/{ACCOUNT}/INBOX.mbox/{STORE_ID}/Data/Attachments/1/2/a.emlx")
    assert emlx.is_excluded_mailbox(("Archive", "Deleted Messages"))
    assert emlx.is_excluded_mailbox(("JUNK",)) and not emlx.is_excluded_mailbox(("Archive", "projects"))


# ── the store locator ────────────────────────────────────────────────

def test_apple_mail_store_picks_the_highest_version_directory(tmp_path):
    from shared.live_sources import apple_mail_store

    (tmp_path / "V9").mkdir()
    (tmp_path / "V10").mkdir()
    (tmp_path / "PersistenceInfo.plist").write_text("x")
    assert apple_mail_store(str(tmp_path)) == str(tmp_path / "V10")
    assert apple_mail_store(str(tmp_path / "V9")) == str(tmp_path / "V9")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError, match="Set up Apple Mail"):
        apple_mail_store(str(empty))
    with pytest.raises(FileNotFoundError):
        apple_mail_store(str(tmp_path / "nowhere"))


def test_apple_mail_store_surfaces_a_permission_refusal(tmp_path, monkeypatch):
    """macOS answers EPERM for ~/Library/Mail without Full Disk Access —
    and ``os.path.isdir`` is False for it too. It must not read as 'no
    Mail here'."""
    from shared import live_sources

    def _denied(path):
        raise PermissionError(1, "Operation not permitted", path)

    monkeypatch.setattr(live_sources.os, "listdir", _denied)
    monkeypatch.setattr(live_sources.os.path, "isdir", lambda p: False)
    with pytest.raises(PermissionError):
        live_sources.apple_mail_store(str(tmp_path / "Mail"))
    assert "Full Disk Access" in live_sources.APPLE_MAIL_ACCESS_HELP


# ── the adapter ──────────────────────────────────────────────────────

@pytest.fixture()
def adapter_factory(tmp_path, monkeypatch):
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("pgvector")
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state"))
    mail_root = tmp_path / "Mail"
    mail_root.mkdir()

    def _make(**kwargs):
        from live_sources.apple_mail_adapter import AppleMailSourceAdapter

        return AppleMailSourceAdapter(dataset_id=5, source_url=str(mail_root), **kwargs)

    _make.root = mail_root
    return _make


def test_the_walk_takes_only_messages_of_real_mailboxes(adapter_factory):
    root = adapter_factory.root
    put(root, ["INBOX"], "1.emlx", emlx_bytes(message()))
    put(root, ["Archive", "projects"], "22.partial.emlx", emlx_bytes(message()), digits=("3", "2"))
    put(root, ["Deleted Messages"], "3.emlx", emlx_bytes(message()))
    put(root, ["Junk"], "4.emlx", emlx_bytes(message()))
    put(root, ["Archive", "Drafts"], "5.emlx", emlx_bytes(message()))
    put(root, ["INBOX"], ".hidden.emlx", emlx_bytes(message()))
    # An .emlx outside a Messages directory, an attachment, Mail's own data.
    stray = os.path.join(str(root), "V10", ACCOUNT, "INBOX.mbox", STORE_ID, "Data", "Attachments", "1")
    os.makedirs(stray)
    open(os.path.join(stray, "note.emlx"), "wb").write(emlx_bytes(message()))
    os.makedirs(os.path.join(str(root), "V10", "MailData"))
    open(os.path.join(str(root), "V10", "MailData", "Envelope Index"), "wb").write(b"sqlite")

    rels = adapter_factory()._walk_processable()
    assert rels == sorted([
        f"V10/{ACCOUNT}/Archive.mbox/projects.mbox/{STORE_ID}/Data/3/2/Messages/22.partial.emlx",
        f"V10/{ACCOUNT}/INBOX.mbox/{STORE_ID}/Data/Messages/1.emlx",
    ])


def _numbered(root, n, start=1):
    """n messages m<start>.. in INBOX, each one second newer than the last."""
    paths = []
    for i in range(start, start + n):
        path = put(root, ["INBOX"], f"{i}.emlx", emlx_bytes(message(subject=f"m{i}")))
        os.utime(path, (1790000000 + i, 1790000000 + i))
        paths.append(path)
    return paths


def _names(rels):
    return sorted(int(os.path.basename(r).split(".")[0]) for r in rels)


def test_every_message_is_mapped_by_default(adapter_factory):
    _numbered(adapter_factory.root, 5)
    assert _names(adapter_factory()._walk_processable()) == [1, 2, 3, 4, 5]
    assert _names(adapter_factory(max_messages=0)._walk_processable()) == [1, 2, 3, 4, 5]


def test_an_explicit_cap_keeps_the_most_recently_changed_messages(adapter_factory):
    _numbered(adapter_factory.root, 5)
    capped = adapter_factory(max_messages=2)
    assert _names(capped._walk_processable()) == [4, 5]
    asyncio.run(capped.fetch_changes_v2(None))
    asyncio.run(capped.fetch_changes_v2(None))
    assert _names(capped._walk_processable()) == [4, 5]          # a cap never backfills


def test_a_large_store_is_mapped_newest_first_then_backfilled(adapter_factory, monkeypatch):
    from live_sources import apple_mail_adapter as mod

    monkeypatch.setattr(mod, "FIRST_TRANCHE", 4)
    monkeypatch.setattr(mod, "BACKFILL_TRANCHE", 3)
    _numbered(adapter_factory.root, 10)
    base = lambda paths: _names(paths)  # noqa: E731

    adapter = adapter_factory()
    first = asyncio.run(adapter.fetch_changes_v2(None))
    assert first.full_state and base(first.new_files) == [7, 8, 9, 10]
    assert adapter.backfill_status() == {"admitted": 4, "total": 10, "complete": False}

    # The dataset is still building: the next sync admits nothing older.
    adapter = adapter_factory()
    adapter.set_backfill_ready(False)
    busy = asyncio.run(adapter.fetch_changes_v2(first.sync_token))
    assert busy.is_empty() and not busy.full_state

    # Idle: one tranche per sync, as a plain delta, until all are in.
    adapter = adapter_factory()
    adapter.set_backfill_ready(True)
    second = asyncio.run(adapter.fetch_changes_v2(busy.sync_token))
    assert not second.full_state and base(second.new_files) == [4, 5, 6]
    assert not second.deleted_files

    adapter = adapter_factory()
    third = asyncio.run(adapter.fetch_changes_v2(second.sync_token))
    assert base(third.new_files) == [1, 2, 3] and not third.deleted_files
    assert adapter.backfill_status() == {"admitted": 10, "total": 10, "complete": True}

    adapter = adapter_factory()
    done = asyncio.run(adapter.fetch_changes_v2(third.sync_token))
    assert done.is_empty()


def test_new_mail_never_pushes_an_older_message_off_the_map(adapter_factory, monkeypatch):
    from live_sources import apple_mail_adapter as mod

    monkeypatch.setattr(mod, "FIRST_TRANCHE", 3)
    monkeypatch.setattr(mod, "BACKFILL_TRANCHE", 2)
    _numbered(adapter_factory.root, 6)
    adapter = adapter_factory()
    first = asyncio.run(adapter.fetch_changes_v2(None))
    assert _names(first.new_files) == [4, 5, 6]

    _numbered(adapter_factory.root, 2, start=7)                  # two messages arrive
    adapter = adapter_factory()
    adapter.set_backfill_ready(False)
    live = asyncio.run(adapter.fetch_changes_v2(first.sync_token))
    assert _names(live.new_files) == [7, 8] and not live.deleted_files
    assert _names(adapter._walk_processable()) == [4, 5, 6, 7, 8]


def test_a_map_from_before_the_backfill_keeps_its_messages_and_widens(adapter_factory, monkeypatch):
    from live_sources import apple_mail_adapter as mod

    monkeypatch.setattr(mod, "FIRST_TRANCHE", 2)
    monkeypatch.setattr(mod, "BACKFILL_TRANCHE", 2)
    _numbered(adapter_factory.root, 7)
    # An earlier build mapped the newest four and left no backfill state.
    old = adapter_factory(max_messages=4)
    token = asyncio.run(old.fetch_changes_v2(None)).sync_token
    assert not os.path.exists(old._backfill_path)

    adapter = adapter_factory()
    same = asyncio.run(adapter.fetch_changes_v2(token))
    assert same.is_empty() and not same.full_state               # nothing retracted, nothing re-read
    assert _names(adapter._walk_processable()) == [4, 5, 6, 7]

    adapter = adapter_factory()
    wider = asyncio.run(adapter.fetch_changes_v2(same.sync_token))
    assert _names(wider.new_files) == [2, 3] and not wider.deleted_files


def test_the_store_is_walked_once_per_fetch(adapter_factory, monkeypatch):
    _numbered(adapter_factory.root, 3)
    adapter = adapter_factory()
    walks = []
    real = os.walk

    def _counting(*args, **kwargs):
        walks.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(os, "walk", _counting)
    asyncio.run(adapter.fetch_changes_v2(None))
    assert len(walks) == 1
    assert adapter._listing is None                              # nothing cached between syncs


def test_a_message_becomes_a_delivery_tagged_with_its_mailbox(adapter_factory, emlx):
    root = adapter_factory.root
    body = "Agreed.\n\nOn Nov 15, 2026, Bob wrote:\n> earlier\n"
    path = put(
        root, ["Archive", "projects"], "7.emlx",
        emlx_bytes(
            message(subject="Re: Status update", body=body, to="bob@example.org, carol@example.org"),
            flags=emlx.FLAG_READ | emlx.FLAG_ANSWERED,
        ),
    )
    adapter = adapter_factory()
    native_id = os.path.relpath(path, str(root))
    skips = []
    d = adapter.materialize_delivery(path, native_id, skips.append)
    assert skips == []
    assert d.native_id == native_id and d.title == "Re: Status update"
    assert d.text == "Re: Status update\n\nAgreed."          # subject + text, quote dropped
    assert d.link == f"file://{path}" and d.mime == "message/rfc822"
    assert d.event_date.isoformat() == "2026-11-16T09:30:00-05:00"
    assert d.metadata == {
        "group": "projects",                 # the tag the legend colours by
        "mailbox": "Archive/projects",
        "sender": "Ada Example",
        "sender_email": "ada@example.org",
        "sender_domain": "example.org",
        "recipients": "bob@example.org, carol@example.org",
        "recipient_count": 2,
        "subject": "Re: Status update",
        "thread": "Status update",
        "thread_ref": "abc-123@example.org",
        "attachments": 0,
        "read": "yes", "flagged": "no", "replied": "yes", "forwarded": "no",
    }
    # Filing does not change what the message says: the same content hash
    # in another mailbox, so a move is a relink, never a re-embedding.
    moved = put(root, ["INBOX"], "7.emlx", open(path, "rb").read())
    d2 = adapter.materialize_delivery(moved, os.path.relpath(moved, str(root)), skips.append)
    assert d2.resolved_hash() == d.resolved_hash()
    assert d2.metadata["group"] == "INBOX" and d2.metadata["mailbox"] == "INBOX"
    # …and the quotes can be kept.
    kept = adapter_factory(strip_quoted=False).materialize_delivery(path, native_id, skips.append)
    assert "earlier" in kept.text


def test_deleted_draft_empty_and_broken_messages_are_skipped_with_a_reason(adapter_factory, emlx):
    from live_sources import apple_mail_adapter as mod

    root = adapter_factory.root
    adapter = adapter_factory()
    cases = [
        (emlx_bytes(message(), flags=emlx.FLAG_DELETED), mod.SKIP_MAIL_DELETED),
        (emlx_bytes(message(), flags=emlx.FLAG_DRAFT), mod.SKIP_MAIL_DELETED),
        (emlx_bytes(message(subject="", body="")), mod.SKIP_MAIL_EMPTY),
        (b"garbage", mod.SKIP_MAIL_UNREADABLE),
    ]
    for n, (data, expected) in enumerate(cases):
        path = put(root, ["INBOX"], f"{n}.emlx", data)
        skips = []
        assert adapter.materialize_delivery(path, os.path.relpath(path, str(root)), skips.append) is None
        assert skips == [expected]


def test_an_unreadable_store_is_an_error_never_an_empty_mailbox(adapter_factory, monkeypatch):
    """Without Full Disk Access a walk would yield nothing, and a sync
    would retract every message. The adapter must fail instead."""
    from live_sources import apple_mail_adapter as mod
    from shared.live_sources import APPLE_MAIL_ACCESS_HELP

    put(adapter_factory.root, ["INBOX"], "1.emlx", emlx_bytes(message()))
    adapter = adapter_factory()

    def _denied(root):
        raise PermissionError(1, "Operation not permitted", root)

    monkeypatch.setattr(mod, "apple_mail_store", _denied)
    with pytest.raises(RuntimeError, match="Full Disk Access"):
        adapter._walk_processable()
    with pytest.raises(RuntimeError) as err:
        asyncio.run(adapter.ensure_ready())
    assert str(err.value) == APPLE_MAIL_ACCESS_HELP
    with pytest.raises(RuntimeError):
        asyncio.run(adapter.fetch_changes_v2(None))


def test_a_subtree_that_cannot_be_listed_fails_the_walk(adapter_factory, monkeypatch):
    from live_sources import apple_mail_adapter as mod

    put(adapter_factory.root, ["INBOX"], "1.emlx", emlx_bytes(message()))
    adapter = adapter_factory()
    real_walk = os.walk

    def _walk(top, onerror=None, **kw):
        onerror(PermissionError(1, "Operation not permitted", top))
        return real_walk(top, **kw)

    monkeypatch.setattr(mod.os, "walk", _walk)
    with pytest.raises(RuntimeError, match="Full Disk Access"):
        adapter._walk_processable()


def test_cleanup_removes_only_the_adapters_state(adapter_factory):
    path = put(adapter_factory.root, ["INBOX"], "1.emlx", emlx_bytes(message()))
    adapter = adapter_factory()
    asyncio.run(adapter.ensure_ready())
    asyncio.run(adapter.fetch_changes_v2(None))
    assert os.path.isdir(adapter._state_dir)
    assert not adapter._state_dir.startswith(str(adapter_factory.root))
    adapter.cleanup()
    assert not os.path.isdir(adapter._state_dir) and os.path.isfile(path)


def test_settings_reach_the_adapter(adapter_factory):
    from live_sources.apple_mail_adapter import DEFAULT_MAX_MESSAGES, AppleMailSourceAdapter

    class _Dataset:
        id = 5
        source_url = str(adapter_factory.root)
        settings = {"mail_max_messages": 500, "mail_strip_quoted": False}

    adapter = AppleMailSourceAdapter.from_dataset(_Dataset())
    assert adapter.max_messages == 500 and adapter.strip_quoted is False
    _Dataset.settings = {}
    adapter = AppleMailSourceAdapter.from_dataset(_Dataset())
    assert adapter.max_messages == DEFAULT_MAX_MESSAGES and adapter.strip_quoted is True


# ── the door: filescape desktop only ─────────────────────────────────

def test_the_mail_door_is_open_only_in_the_filescape_desktop_app():
    from shared.app_registry import (
        SURFACE_ELECTRON, SURFACE_WEB, UPLOAD_MAIL, allowed_upload_methods, list_apps,
    )

    open_on = {
        (app.slug, surface)
        for app in list_apps()
        for surface in (SURFACE_WEB, SURFACE_ELECTRON)
        if UPLOAD_MAIL in allowed_upload_methods(app, surface)
    }
    assert open_on == {("filescape", SURFACE_ELECTRON)}


def test_the_apple_mail_source_is_registered_v2_only_and_routed_to_its_door():
    from shared.engine_routing import DOOR_V2_SUPPORT, V2_DEFAULT
    from shared.live_sources import get_source_spec

    spec = get_source_spec("apple_mail")
    assert spec is not None and spec.extra["v2_only"] and spec.extra["local_path_source"]
    assert spec.extra["default_source_url"] == "~/Library/Mail"
    assert DOOR_V2_SUPPORT["mail"] == (V2_DEFAULT, None)



def test_the_apple_mail_source_type_is_gated_on_the_mail_door():
    pytest.importorskip("fastapi")  # app_gating is the app server's HTTP boundary
    sys.path.insert(0, os.path.join(ROOT, "app_server"))
    try:
        import app_gating
    finally:
        sys.path.remove(os.path.join(ROOT, "app_server"))
    assert app_gating.live_source_upload_method("apple_mail") == "mail"
    assert app_gating.live_source_upload_method("folder") == "live-folder"
    assert app_gating.live_source_upload_method("git") == "live-url"


def test_mail_settings_are_validated():
    from shared.ai_client.settings_schema import PipelineSettings

    s = PipelineSettings(mail_max_messages=0, mail_strip_quoted=False)
    assert s.mail_max_messages == 0 and s.mail_strip_quoted is False
    with pytest.raises(Exception):
        PipelineSettings(mail_max_messages=-1)


def test_an_implausible_date_header_falls_back_to_the_received_time(emlx):
    """A sender's broken clock (1970, 2000, 2099) must not stretch the
    timeline over decades: Mail's own receive time is used instead."""
    for bad in ("Thu, 1 Jan 1970 00:00:00 +0000", "Mon, 1 Jan 9999 23:59:59 -1200"):
        mail = emlx.parse_emlx_bytes(emlx_bytes(message(date=bad), received=1790000000))
        assert mail.ok and int(mail.date.timestamp()) == 1790000000, bad
    # Neither date usable: no date (the adapter then uses the file time).
    none = emlx.parse_emlx_bytes(emlx_bytes(message(date="Thu, 1 Jan 1970 00:00:00 +0000"), received=5))
    assert none.ok and none.date is None


def test_a_runaway_subject_is_clipped(emlx):
    mail = emlx.parse_emlx_bytes(emlx_bytes(message(subject="x" * 50000)))
    assert mail.ok and len(mail.subject) == emlx.MAX_SUBJECT_CHARS
