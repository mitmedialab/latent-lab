"""The v2 file lane (ADR-081): documents and per-file metadata.

Pure tests — no database. They pin

- ``utils/document_text.py``: the in-process text extractors for PDF (the
  text layer, via pypdfium2), DOCX, PPTX and XLSX (stdlib), and that a file
  they cannot read comes back with a reason instead of raising;
- ``ingest_v2._materialize_delivery`` / ``changes_to_batch``: a document
  becomes a delivery of its text, every delivery carries the file's
  metadata (``group`` = MIME type, as the legacy folder ingest records it),
  and what the lane cannot read yet is counted by reason, never silent.

- the image lane (phase 3): an image file is an image item whose identity
  is the file's bytes, unless the dataset's ``include_images`` is off;
- the parser lane (phase 2): scanned PDFs and legacy Office files travel
  as a ``raw_ref`` when the parser service is on, and
  ``utils/document_parse.py`` reads one for the ``parse`` step without
  ever raising.

The Postgres-backed end of the same lane (items, served group / metadata,
refresh of unchanged items, the full re-read) is in
``tests/test_redesign_p2_doors.py``.
"""

import os
import sys
import zipfile

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
PS_DIR = os.path.join(ROOT, "processing_server")
if PS_DIR not in sys.path:
    sys.path.insert(0, PS_DIR)


# ── fixtures: real files, built by hand ──────────────────────────────

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def write_docx(path, paragraphs):
    body = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(
            "word/document.xml",
            f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>',
        )
    return path


def write_pptx(path, slides):
    with zipfile.ZipFile(path, "w") as z:
        # Written out of order on purpose: slide10 must not sort before slide2.
        for number in sorted(slides, reverse=True):
            runs = "".join(
                f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in slides[number]
            )
            z.writestr(
                f"ppt/slides/slide{number}.xml",
                f'<?xml version="1.0"?><p:sld xmlns:p="{P}" xmlns:a="{A}">{runs}</p:sld>',
            )
    return path


def write_xlsx(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "xl/sharedStrings.xml",
            f'<?xml version="1.0"?><sst xmlns="{X}"><si><t>Region</t></si>'
            f"<si><t>Revenue</t></si><si><r><t>North</t></r><r><t> America</t></r></si></sst>",
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<?xml version="1.0"?><worksheet xmlns="{X}"><sheetData>'
            '<row><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
            '<row><c t="s"><v>2</v></c><c><v>1250</v></c></row>'
            '<row><c t="inlineStr"><is><t>inline note</t></is></c></row>'
            "</sheetData></worksheet>",
        )
    return path


def write_pdf(path, lines):
    """A minimal one-page PDF with a real text layer (Helvetica)."""
    text_ops = "BT /F1 12 Tf 72 720 Td " + " ".join(
        f"({line}) Tj 0 -16 Td" for line in lines
    ) + " ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text_ops), text_ops.encode()),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref,
    )
    with open(path, "wb") as fh:
        fh.write(bytes(out))
    return path


# ── utils/document_text.py ───────────────────────────────────────────

def test_docx_text_is_its_paragraphs(tmp_path):
    from utils.document_text import extract_document_text

    doc = extract_document_text(
        str(write_docx(tmp_path / "notes.docx", ["Quarterly plan", "Ship the folder lane"]))
    )
    assert doc.text == "Quarterly plan\n\nShip the folder lane"
    assert doc.parser == "docx" and doc.reason is None


def test_pptx_slides_come_out_in_numeric_order(tmp_path):
    from utils.document_text import extract_document_text

    slides = {1: ["Title slide"], 2: ["Second"], 10: ["Tenth and last"]}
    doc = extract_document_text(str(write_pptx(tmp_path / "deck.pptx", slides)))
    assert doc.text == "Title slide\n\nSecond\n\nTenth and last"
    assert doc.parser == "pptx" and doc.units == 3


def test_xlsx_rows_resolve_shared_inline_and_numeric_cells(tmp_path):
    from utils.document_text import extract_document_text

    doc = extract_document_text(str(write_xlsx(tmp_path / "book.xlsx")))
    assert doc.text == "Region | Revenue\nNorth America | 1250\ninline note"
    assert doc.parser == "xlsx" and doc.units == 1


def test_pdf_text_layer_is_read_with_pdfium(tmp_path):
    pytest.importorskip("pypdfium2")
    from utils.document_text import extract_document_text

    doc = extract_document_text(
        str(write_pdf(tmp_path / "paper.pdf", ["Latent landscapes", "of a folder"]))
    )
    assert doc.parser == "pdfium" and doc.units == 1
    assert "Latent landscapes" in doc.text and "of a folder" in doc.text


def test_pdf_without_a_text_layer_says_it_needs_ocr(tmp_path):
    pytest.importorskip("pypdfium2")
    from utils.document_text import extract_document_text

    doc = extract_document_text(str(write_pdf(tmp_path / "scan.pdf", [])))
    assert doc.text is None
    assert "no text layer" in doc.reason


@pytest.mark.parametrize(
    "name, payload, expect",
    [
        ("broken.docx", b"this is not a zip archive", "bad archive"),
        ("old.doc", b"\xd0\xcf\x11\xe0", "parser service"),
        ("notes.txt", b"plain", "not a document format"),
    ],
)
def test_unreadable_files_return_a_reason_and_never_raise(tmp_path, name, payload, expect):
    from utils.document_text import extract_document_text

    path = tmp_path / name
    path.write_bytes(payload)
    doc = extract_document_text(str(path))
    assert doc.text is None and expect in doc.reason


def test_a_docx_without_a_body_part_is_refused_with_a_reason(tmp_path):
    from utils.document_text import extract_document_text

    path = tmp_path / "empty.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
    doc = extract_document_text(str(path))
    assert doc.text is None and "word/document.xml" in doc.reason


def test_long_documents_are_clipped_on_a_word_boundary(tmp_path):
    from utils.document_text import extract_document_text

    words = " ".join(f"word{i}" for i in range(2000))
    doc = extract_document_text(str(write_docx(tmp_path / "long.docx", [words])), max_chars=1000)
    assert len(doc.text) <= 1000
    assert doc.text.split()[-1].startswith("word") and words.startswith(doc.text)
    assert doc.parser == "docx"


# ── ingest_v2: deliveries, metadata, skips ───────────────────────────

class _Adapter:
    """The slice of a filesystem LiveSourceAdapter the translation reads."""

    def __init__(self, root):
        self.work_tree = str(root)

    def link_for(self, identifier):
        return f"file://{identifier}"


class _Changes:
    def __init__(self, new=(), modified=(), deleted=()):
        self.new_files = list(new)
        self.modified_files = list(modified)
        self.deleted_files = list(deleted)
        self.renamed_files = []


@pytest.fixture()
def ingest_v2():
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("pgvector")
    import ingest_v2 as module

    return module


def test_file_metadata_carries_the_legacy_group_and_the_new_fields(ingest_v2):
    meta = ingest_v2.file_metadata(
        "reports/2024/q3.pdf", "application/pdf", 20480, parser="pdfium", units=12
    )
    assert meta == {
        "group": "application/pdf",          # what the legacy lane colours by
        "folder": "reports/2024",
        "top_folder": "reports",
        "extension": ".pdf",
        "size_bytes": 20480,
        "parser": "pdfium",
        "pages": 12,
    }
    # A file at the top of the source, without an extension or a page count:
    top = ingest_v2.file_metadata("README", "application/octet-stream", 5, parser="text")
    assert top == {
        "group": "application/octet-stream", "folder": "/", "top_folder": "/",
        "size_bytes": 5, "parser": "text",
    }


def test_a_document_is_delivered_as_its_text_with_metadata(ingest_v2, tmp_path):
    (tmp_path / "work").mkdir()
    path = write_docx(tmp_path / "work" / "plan.docx", ["Roadmap", "Folder lane first"])
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    assert d.native_id == "work/plan.docx" and d.title == "plan.docx"
    assert d.text == "Roadmap\n\nFolder lane first"
    assert d.link == f"file://{path}"
    assert d.mime.endswith("wordprocessingml.document")
    assert d.metadata["group"] == d.mime
    assert d.metadata["folder"] == "work" and d.metadata["top_folder"] == "work"
    assert d.metadata["extension"] == ".docx" and d.metadata["parser"] == "docx"
    assert d.metadata["size_bytes"] == os.path.getsize(path)
    assert d.event_date is not None  # mtime, like the legacy folder ingest


def test_a_text_file_keeps_its_content_and_gains_metadata(ingest_v2, tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# Notes\nplain markdown")
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    assert d.text == "# Notes\nplain markdown"
    assert d.metadata == {
        "group": "text/markdown", "folder": "/", "top_folder": "/",
        "extension": ".md", "size_bytes": path.stat().st_size, "parser": "text",
    }


def test_metadata_never_changes_the_content_identity(ingest_v2, tmp_path):
    """The diff engine compares content hashes; metadata must not be part of
    them, or recording a new field would re-embed every file."""
    path = tmp_path / "a.txt"
    path.write_text("same words")
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    from shared.ingest import ItemDelivery

    assert d.resolved_hash() == ItemDelivery(native_id="a.txt", text="same words").resolved_hash()


def test_what_the_lane_cannot_read_is_counted_by_reason_and_retracted(ingest_v2, tmp_path, monkeypatch):
    monkeypatch.setattr(ingest_v2, "MAX_TEXT_BYTES", 64)
    write_docx(tmp_path / "ok.docx", ["kept"])
    (tmp_path / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    (tmp_path / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    (tmp_path / "broken.docx").write_bytes(b"not a zip")
    (tmp_path / "blank.txt").write_text("   \n")
    (tmp_path / "big.txt").write_text("x" * 200)
    (tmp_path / "latin.txt").write_bytes(b"caf\xe9 au lait")
    names = ["ok.docx", "photo.png", "old.doc", "broken.docx", "blank.txt", "big.txt", "latin.txt"]

    skipped = {}
    deliveries, retractions = ingest_v2.changes_to_batch(
        _Adapter(tmp_path), _Changes(new=[str(tmp_path / n) for n in names]),
        skipped=skipped, include_images=False,
    )
    assert [d.native_id for d in deliveries] == ["ok.docx"]
    # A changed file that yields no item is retracted (a no-op when it was
    # never ingested), so a file that lost its text never serves stale content.
    assert sorted(retractions) == sorted(n for n in names if n != "ok.docx")
    assert skipped == {
        ingest_v2.SKIP_IMAGE: 1,
        ingest_v2.SKIP_PARSER_ONLY: 1,
        ingest_v2.SKIP_NO_TEXT: 1,
        ingest_v2.SKIP_EMPTY: 1,
        ingest_v2.SKIP_TOO_LARGE: 1,
        ingest_v2.SKIP_UNREADABLE: 1,
    }


def test_an_oversized_document_is_skipped_before_it_is_opened(ingest_v2, tmp_path, monkeypatch):
    path = write_docx(tmp_path / "huge.docx", ["content"])
    monkeypatch.setattr(ingest_v2, "MAX_DOCUMENT_BYTES", 8)
    skipped = {}
    assert ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path), skipped=skipped) is None
    assert skipped == {ingest_v2.SKIP_TOO_LARGE: 1}


def test_v2_source_config_maps_the_group_column():
    from shared.live_sources import v2_source_config

    assert v2_source_config("folder") == {
        "source_type": "folder", "field_map": {"group": "group"},
    }


# ── phase 2: the parser lane ─────────────────────────────────────────

def test_pdf_scan_is_flagged_for_the_parser_and_a_broken_file_is_not(tmp_path):
    pytest.importorskip("pypdfium2")
    from utils.document_text import extract_document_text

    scan = extract_document_text(str(write_pdf(tmp_path / "scan.pdf", [])))
    assert scan.text is None and scan.needs_parser and scan.units == 1
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")
    doc = extract_document_text(str(broken))
    assert doc.text is None and not doc.needs_parser


def test_parser_only_files_are_delivered_as_raw_refs_when_the_parser_is_on(
    ingest_v2, tmp_path, monkeypatch
):
    import hashlib

    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: True)
    (tmp_path / "old").mkdir()
    path = tmp_path / "old" / "memo.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0 legacy word bytes")
    skipped = {}
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path), skipped=skipped)
    assert skipped == {}
    assert d.native_id == "old/memo.doc" and d.title == "memo.doc"
    # No inline content: the per-item parse job reads the file.
    assert d.text is None and d.parts is None and d.resolved_parts() is None
    assert d.raw_ref == f"file://{path}"
    assert d.content_hash == hashlib.sha256(path.read_bytes()).hexdigest()
    assert d.resolved_hash() == d.content_hash
    assert d.mime == "application/msword"
    assert d.metadata["group"] == "application/msword"
    assert d.metadata["parser"] == "parser-service" and d.metadata["folder"] == "old"
    assert d.link == f"file://{path}" and d.event_date is not None


def test_a_scanned_pdf_follows_the_parser_switch(ingest_v2, tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    path = write_pdf(tmp_path / "scan.pdf", [])

    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: False)
    skipped = {}
    assert ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path), skipped=skipped) is None
    assert skipped == {ingest_v2.SKIP_NO_TEXT: 1}

    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: True)
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    assert d.raw_ref == f"file://{path}" and d.resolved_parts() is None
    assert d.metadata["pages"] == 1 and d.metadata["parser"] == "parser-service"


def test_a_pdf_with_a_text_layer_never_goes_to_the_parser(ingest_v2, tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: True)
    path = write_pdf(tmp_path / "paper.pdf", ["Readable text"])
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    assert d.raw_ref is None and "Readable text" in d.text
    assert d.metadata["parser"] == "pdfium"


def test_an_oversized_parser_file_is_skipped_unhashed(ingest_v2, tmp_path, monkeypatch):
    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: True)
    monkeypatch.setattr(ingest_v2, "MAX_DOCUMENT_BYTES", 4)
    path = tmp_path / "big.ppt"
    path.write_bytes(b"0123456789")
    skipped = {}
    assert ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path), skipped=skipped) is None
    assert skipped == {ingest_v2.SKIP_TOO_LARGE: 1}


@pytest.fixture()
def document_parse(tmp_path, monkeypatch):
    from utils import document_parse as module

    monkeypatch.setenv("OCR_PARSING", "true")
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "allowed"))
    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "repos"))
    (tmp_path / "allowed").mkdir()
    (tmp_path / "repos" / "7").mkdir(parents=True)
    return module


def test_parse_raw_file_returns_the_parser_text(document_parse, tmp_path, monkeypatch):
    path = tmp_path / "allowed" / "scan.pdf"
    path.write_bytes(b"%PDF scan")
    seen = []

    def _service(p, mime, name):
        seen.append((p, mime, name))
        return {"text": "  recognised words  "}

    monkeypatch.setattr(document_parse, "_parse_with_service", _service)
    text, parser_id, reason = document_parse.parse_raw_file(
        f"file://{path}", "application/pdf", "scan.pdf"
    )
    assert (text, parser_id, reason) == ("recognised words", "parser-service", None)
    assert seen == [(os.path.realpath(path), "application/pdf", "scan.pdf")]
    # A git / Drive working tree is an allowed root too.
    tree_file = tmp_path / "repos" / "7" / "old.doc"
    tree_file.write_bytes(b"x")
    assert document_parse.parse_raw_file(f"file://{tree_file}", None, "old.doc")[0] == "recognised words"


def test_parse_raw_file_never_raises_and_always_says_why(document_parse, tmp_path, monkeypatch):
    inside = tmp_path / "allowed" / "scan.pdf"
    inside.write_bytes(b"%PDF scan")
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes(b"%PDF")
    calls = []
    monkeypatch.setattr(
        document_parse, "_parse_with_service", lambda *a: calls.append(a) or {"text": "t"}
    )

    def reason_for(ref):
        text, parser_id, reason = document_parse.parse_raw_file(ref, "application/pdf", "f.pdf")
        assert text is None and parser_id is None
        return reason

    # Nothing outside the allowed roots is ever opened or sent.
    assert "outside every allowed source root" in reason_for(f"file://{outside}")
    assert "outside every allowed source root" in reason_for(
        f"file://{tmp_path}/allowed/../elsewhere.pdf"
    )
    assert "not a local file reference" in reason_for("https://example.com/a.pdf")
    assert "not a local file reference" in reason_for(None)
    assert "no such file" in reason_for(f"file://{tmp_path}/allowed/missing.pdf")
    assert calls == []

    monkeypatch.setattr(
        document_parse, "_parse_with_service", lambda *a: {"text": "", "error": "Timeout"}
    )
    assert reason_for(f"file://{inside}") == "parser service: Timeout"
    monkeypatch.setattr(document_parse, "_parse_with_service", lambda *a: {})
    assert "returned no text" in reason_for(f"file://{inside}")

    def _boom(*a):
        raise ConnectionError("refused")

    monkeypatch.setattr(document_parse, "_parse_with_service", _boom)
    assert "ConnectionError" in reason_for(f"file://{inside}")

    monkeypatch.setenv("OCR_PARSING", "false")
    assert "disabled" in reason_for(f"file://{inside}")


# ── phase 3: image files ─────────────────────────────────────────────

def test_an_image_file_is_an_image_item_identified_by_its_bytes(ingest_v2, tmp_path):
    import hashlib

    (tmp_path / "trips").mkdir()
    path = tmp_path / "trips" / "harbour.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x01" * 40)
    skipped = {}
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path), skipped=skipped)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert skipped == {}
    assert d.native_id == "trips/harbour.png" and d.modality == "image"
    assert d.text is None and d.raw_ref is None
    [part] = d.parts
    assert (part.field, part.modality) == ("image", "image")
    assert part.media_ref == f"file://{path}"
    # The ref is the same after an in-place edit; the bytes are not.
    assert part.content_hash == digest and part.part_hash() == digest
    assert part.to_payload()["content_hash"] == digest
    assert d.resolved_hash() == digest
    assert d.mime == "image/png" and d.link == f"file://{path}"
    assert d.metadata == {
        "group": "image/png", "folder": "trips", "top_folder": "trips",
        "extension": ".png", "size_bytes": path.stat().st_size, "parser": "image",
    }

    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x02" * 40)
    edited = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    assert edited.parts[0].media_ref == part.media_ref
    assert edited.resolved_hash() != digest


def test_include_images_off_skips_image_files_with_a_reason(ingest_v2, tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 20)
    skipped = {}
    d = ingest_v2._materialize_delivery(
        _Adapter(tmp_path), str(path), skipped=skipped, include_images=False
    )
    assert d is None and skipped == {ingest_v2.SKIP_IMAGE: 1}


def test_a_text_part_payload_is_unchanged_by_the_media_identity_field():
    from shared.ingest import ContentPart

    assert ContentPart(field="text", text="hello").to_payload() == {
        "field": "text", "text": "hello", "media_ref": None, "modality": "text",
    }


def test_local_source_file_accepts_only_files_under_a_source_root(tmp_path, monkeypatch):
    from shared.live_sources import FILE_SOURCE_TYPES, local_source_file

    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "allowed"))
    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "repos"))
    (tmp_path / "allowed").mkdir()
    inside = tmp_path / "allowed" / "a.png"
    inside.write_bytes(b"x")
    outside = tmp_path / "b.png"
    outside.write_bytes(b"x")
    assert local_source_file(f"file://{inside}") == (os.path.realpath(inside), None)
    assert local_source_file(f"file://{outside}")[0] is None
    assert local_source_file(f"file://{tmp_path}/allowed/../b.png")[0] is None
    assert local_source_file("https://example.com/a.png")[0] is None
    assert local_source_file(f"file://{tmp_path}/allowed/missing.png") == (None, "no such file")
    assert set(FILE_SOURCE_TYPES) == {"folder", "git", "gdrive"}


# ── phase 4: RTF (the last text format the legacy lane converted) ────

def test_rtf_is_delivered_as_prose_not_markup(ingest_v2, tmp_path):
    pytest.importorskip("striprtf")
    path = tmp_path / "letter.rtf"
    path.write_text(r"{\rtf1\ansi{\fonttbl{\f0 Helvetica;}}\f0\fs24 Dear reader, \b bold\b0  words.}")
    d = ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path))
    assert "Dear reader" in d.text and "bold" in d.text
    assert "\\rtf1" not in d.text and "fonttbl" not in d.text
    assert d.metadata["parser"] == "rtf" and d.metadata["group"] == "application/rtf"


def test_rtf_that_cannot_be_converted_is_skipped_with_a_reason(ingest_v2, tmp_path, monkeypatch):
    monkeypatch.setattr(ingest_v2, "_rtf_to_text", lambda raw: None)
    path = tmp_path / "letter.rtf"
    path.write_text(r"{\rtf1 hello}")
    skipped = {}
    assert ingest_v2._materialize_delivery(_Adapter(tmp_path), str(path), skipped=skipped) is None
    assert skipped == {ingest_v2.SKIP_NO_TEXT: 1}
