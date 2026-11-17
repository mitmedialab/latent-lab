"""Text of a document file, extracted locally (the v2 file lane, ADR-081).

The v2 live sync (``ingest_v2``) reads a changed file into a delivery. Until
this module it could only do that for UTF-8 text: a PDF or an Office
document failed the decode and was skipped, so a watched folder of PDFs —
the common case for the filescape desktop app — produced an empty map.

Everything here runs in-process, with no service round trip:

- **PDF** — the text layer, page by page, through pypdfium2 (PDFium ships
  inside the wheel, so it works in the desktop app as well as in Docker).
- **DOCX / PPTX / XLSX** — these are ZIP archives of XML; the text runs are
  read with the standard library (paragraphs, slides in order, shared
  strings and inline cell text).

What it deliberately does NOT do: OCR (a scanned PDF has no text layer),
the legacy binary Office formats (``.doc`` / ``.ppt`` / ``.xls``) and
layout analysis. Those need the parser service, which costs seconds to
minutes per file, so they are read by the per-item ``parse`` job
(``utils/document_parse.py``) rather than inside the one ``source_sync``
job. A file this module cannot read is reported with a reason, never
silently dropped.

Dependency-light on purpose (stdlib at import time; pypdfium2 is imported
lazily) so unit tests and the app server can import it.
"""

from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass
from typing import Callable, Dict, Optional
from xml.etree import ElementTree

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: Extension → MIME for the formats extracted here.
DOCUMENT_EXTENSIONS: Dict[str, str] = {
    ".pdf": PDF_MIME,
    ".docx": DOCX_MIME,
    ".pptx": PPTX_MIME,
    ".xlsx": XLSX_MIME,
}

#: Extensions the deployment accepts that are documents but need the parser
#: service (no local extractor): named so the skip reason can say why.
PARSER_ONLY_EXTENSIONS = {".doc", ".ppt", ".xls"}

#: Cap on a single archive member read from an Office file, so a crafted
#: archive cannot expand without bound in the worker.
MAX_XML_MEMBER_BYTES = 64 * 1024 * 1024

_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DRAWING_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


@dataclass(frozen=True)
class ExtractedDocument:
    """The outcome for one file. ``text`` is None when nothing usable came
    out, and ``reason`` then says why (for the sync's log line)."""

    text: Optional[str]
    #: Which extractor produced the text (recorded as item metadata, so a
    #: map can be filtered by how its files were read).
    parser: Optional[str] = None
    reason: Optional[str] = None
    #: Page / slide / sheet count where the format has one.
    units: Optional[int] = None
    #: True when the file is sound but only the parser service can read it
    #: (a scanned PDF: pages, no text layer).
    needs_parser: bool = False


def document_mime(path: str) -> Optional[str]:
    """The MIME type when ``path`` is a document this module extracts."""
    return DOCUMENT_EXTENSIONS.get(os.path.splitext(path)[1].lower())


def needs_parser_service(path: str) -> bool:
    """True for a document format only the parser service can read."""
    return os.path.splitext(path)[1].lower() in PARSER_ONLY_EXTENSIONS


def _tidy(text: str) -> str:
    """Collapse the whitespace noise extractors leave behind without
    touching paragraph breaks."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pdf(path: str) -> ExtractedDocument:
    try:
        import pypdfium2 as pdfium
    except Exception as exc:  # noqa: BLE001 — optional dependency
        return ExtractedDocument(None, reason=f"pypdfium2 is not installed ({exc})")
    pages = []
    pdf = pdfium.PdfDocument(path)
    try:
        count = len(pdf)
        for index in range(count):
            page = pdf[index]
            textpage = page.get_textpage()
            try:
                pages.append(textpage.get_text_bounded())
            finally:
                textpage.close()
                page.close()
    finally:
        pdf.close()
    text = _tidy("\n\n".join(pages))
    if not text:
        return ExtractedDocument(
            None,
            reason="the PDF has no text layer (a scan); it needs OCR from the parser service",
            units=count,
            needs_parser=count > 0,
        )
    return ExtractedDocument(text, parser="pdfium", units=count)


def _read_member(archive: zipfile.ZipFile, name: str) -> Optional[bytes]:
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_XML_MEMBER_BYTES:
        raise ValueError(f"{name} is {info.file_size} bytes uncompressed; refused")
    return archive.read(name)


def _xml(data: bytes):
    # ElementTree does not resolve external entities, and Python's expat
    # refuses the entity-expansion blow-ups, so plain fromstring is safe
    # for these (untrusted) archive members.
    return ElementTree.fromstring(data)


def _numbered(names, pattern: str):
    """Archive members matching ``pattern`` (one capture group: the number),
    in numeric order."""
    found = []
    for name in names:
        m = re.fullmatch(pattern, name)
        if m:
            found.append((int(m.group(1)), name))
    return [name for _, name in sorted(found)]


def _docx(path: str) -> ExtractedDocument:
    with zipfile.ZipFile(path) as archive:
        data = _read_member(archive, "word/document.xml")
        if data is None:
            return ExtractedDocument(None, reason="not a Word document (no word/document.xml)")
        root = _xml(data)
    paragraphs = []
    for para in root.iter(f"{_WORD_NS}p"):
        runs = []
        for node in para.iter():
            if node.tag == f"{_WORD_NS}t":
                runs.append(node.text or "")
            elif node.tag == f"{_WORD_NS}tab":
                runs.append("\t")
            elif node.tag in (f"{_WORD_NS}br", f"{_WORD_NS}cr"):
                runs.append("\n")
        line = "".join(runs).strip()
        if line:
            paragraphs.append(line)
    text = _tidy("\n\n".join(paragraphs))
    if not text:
        return ExtractedDocument(None, reason="the document has no text")
    return ExtractedDocument(text, parser="docx")


def _pptx(path: str) -> ExtractedDocument:
    slides = []
    with zipfile.ZipFile(path) as archive:
        names = _numbered(archive.namelist(), r"ppt/slides/slide(\d+)\.xml")
        for name in names:
            data = _read_member(archive, name)
            if data is None:
                continue
            lines = []
            for para in _xml(data).iter(f"{_DRAWING_NS}p"):
                line = "".join(
                    node.text or "" for node in para.iter(f"{_DRAWING_NS}t")
                ).strip()
                if line:
                    lines.append(line)
            if lines:
                slides.append("\n".join(lines))
    text = _tidy("\n\n".join(slides))
    if not text:
        return ExtractedDocument(None, reason="the presentation has no text", units=len(names))
    return ExtractedDocument(text, parser="pptx", units=len(names))


def _xlsx(path: str) -> ExtractedDocument:
    with zipfile.ZipFile(path) as archive:
        shared = []
        data = _read_member(archive, "xl/sharedStrings.xml")
        if data is not None:
            for entry in _xml(data).iter(f"{_SHEET_NS}si"):
                shared.append(
                    "".join(node.text or "" for node in entry.iter(f"{_SHEET_NS}t"))
                )
        names = _numbered(archive.namelist(), r"xl/worksheets/sheet(\d+)\.xml")
        sheets = []
        for name in names:
            data = _read_member(archive, name)
            if data is None:
                continue
            rows = []
            for row in _xml(data).iter(f"{_SHEET_NS}row"):
                cells = []
                for cell in row.iter(f"{_SHEET_NS}c"):
                    kind = cell.get("t")
                    value = cell.find(f"{_SHEET_NS}v")
                    if kind == "s" and value is not None and value.text:
                        try:
                            cells.append(shared[int(value.text)])
                        except (ValueError, IndexError):
                            continue
                    elif kind == "inlineStr":
                        cells.append(
                            "".join(node.text or "" for node in cell.iter(f"{_SHEET_NS}t"))
                        )
                    elif value is not None and value.text:
                        cells.append(value.text)
                cells = [c.strip() for c in cells if c and c.strip()]
                if cells:
                    rows.append(" | ".join(cells))
            if rows:
                sheets.append("\n".join(rows))
    text = _tidy("\n\n".join(sheets))
    if not text:
        return ExtractedDocument(None, reason="the workbook has no cell text", units=len(names))
    return ExtractedDocument(text, parser="xlsx", units=len(names))


_EXTRACTORS: Dict[str, Callable[[str], ExtractedDocument]] = {
    PDF_MIME: _pdf,
    DOCX_MIME: _docx,
    PPTX_MIME: _pptx,
    XLSX_MIME: _xlsx,
}


def extract_document_text(path: str, max_chars: Optional[int] = None) -> ExtractedDocument:
    """Extract ``path``'s text. Never raises: a damaged, encrypted or
    unsupported file comes back with ``text=None`` and a ``reason``.

    ``max_chars`` truncates very long documents (the text rides in job
    payloads); the cut is on a whitespace boundary where one is near."""
    mime = document_mime(path)
    if mime is None:
        if needs_parser_service(path):
            return ExtractedDocument(
                None,
                reason="legacy Office formats (.doc / .ppt / .xls) need the parser service",
            )
        return ExtractedDocument(None, reason="not a document format")
    try:
        result = _EXTRACTORS[mime](path)
    except zipfile.BadZipFile:
        return ExtractedDocument(None, reason="not a valid Office file (bad archive)")
    except Exception as exc:  # noqa: BLE001 — encrypted / damaged / malformed
        return ExtractedDocument(None, reason=f"{type(exc).__name__}: {exc}")
    if result.text and max_chars and len(result.text) > max_chars:
        cut = result.text.rfind(" ", int(max_chars * 0.98), max_chars)
        clipped = result.text[: cut if cut > 0 else max_chars].rstrip()
        return ExtractedDocument(clipped, parser=result.parser, units=result.units)
    return result
