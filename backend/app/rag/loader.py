"""Parse uploaded files into page-level text, then chunk them for indexing."""

import io
import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import BinaryIO

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".markdown", ".docx"}


class UnsupportedFileError(ValueError):
    pass


# Limits that keep a small upload from expanding into something that exhausts memory or CPU.
MAX_PDF_PAGES = 1000
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024  # a .docx is a zip file; this is its total size once unpacked
MAX_ZIP_RATIO = 200  # unpacked size / packed size (ordinary documents are far below this)


def validate_upload(filename: str, source: BinaryIO) -> None:
    """Reject a file whose contents don't match its name or that is built to blow up when parsed.

    Cheap checks only (a few bytes, or a zip's table of contents): nothing is parsed here.
    """
    ext = PurePath(filename).suffix.lower()
    head = source.read(1024)
    source.seek(0)
    if ext == ".pdf":
        if b"%PDF-" not in head:
            raise UnsupportedFileError(f"'{filename}' is not a PDF file")
    elif ext == ".docx":
        _check_docx_zip(filename, head, source)
    elif ext in {".txt", ".md", ".markdown"} and b"\x00" in head:
        raise UnsupportedFileError(f"'{filename}' looks like a binary file, not text")


def _check_docx_zip(filename: str, head: bytes, source: BinaryIO) -> None:
    import zipfile

    if not head.startswith(b"PK\x03\x04"):
        raise UnsupportedFileError(f"'{filename}' is not a Word (.docx) file")
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if "word/document.xml" not in {i.filename for i in infos}:
                raise UnsupportedFileError(f"'{filename}' is not a Word (.docx) file")
            unpacked = sum(i.file_size for i in infos)
            packed = max(sum(i.compress_size for i in infos), 1)
            if len(infos) > MAX_ZIP_ENTRIES or unpacked > MAX_ZIP_UNCOMPRESSED or unpacked / packed > MAX_ZIP_RATIO:
                raise UnsupportedFileError(f"'{filename}' expands to an unreasonable size and was rejected")
    except zipfile.BadZipFile as exc:
        raise UnsupportedFileError(f"'{filename}' is a damaged Word (.docx) file") from exc
    finally:
        source.seek(0)


@dataclass
class Page:
    text: str
    page: int | None


def _ocr_pdf_page(data: bytes, index: int) -> str:
    """Read one scanned PDF page with Tesseract. Needs the optional OCR packages (see requirements-ocr.txt)."""
    try:
        import pypdfium2
        import pytesseract
    except ImportError as exc:
        raise ValueError(
            "This PDF looks scanned and OCR_ENABLED is on, but the OCR packages are not installed."
        ) from exc
    pdf = pypdfium2.PdfDocument(data)
    try:
        image = pdf[index].render(scale=2).to_pil()
        return pytesseract.image_to_string(image)
    except pytesseract.TesseractNotFoundError as exc:
        raise ValueError("OCR is enabled but the Tesseract program is not installed on the server.") from exc
    finally:
        pdf.close()


def extract_pages(filename: str, data: bytes, *, ocr: bool = False) -> list[Page]:
    """Parse a file into pages of text. With ``ocr``, PDF pages without a text layer are read by OCR."""
    ext = PurePath(filename).suffix.lower()
    if ext in SUPPORTED_EXTENSIONS:
        validate_upload(filename, io.BytesIO(data))
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise UnsupportedFileError(f"'{filename}' has {len(reader.pages)} pages; the limit is {MAX_PDF_PAGES}")
        pages = []
        for i, p in enumerate(reader.pages):
            text = p.extract_text() or ""
            if ocr and not text.strip():
                text = _ocr_pdf_page(data, i)
            pages.append(Page(text, i + 1))
        return pages
    if ext == ".docx":
        import docx

        return [Page(_docx_text(docx.Document(io.BytesIO(data))), None)]
    if ext in {".txt", ".md", ".markdown"}:
        return [Page(data.decode("utf-8", errors="replace"), None)]
    raise UnsupportedFileError(
        f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
    )


def _docx_text(document) -> str:
    """Paragraphs and tables in document order (tables become one ' | '-separated line per row)."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    lines: list[str] = []
    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            lines.append(Paragraph(child, document).text)
        elif child.tag.endswith("}tbl"):
            for row in Table(child, document).rows:
                cells: list[str] = []
                for cell in row.cells:
                    text = cell.text.strip()
                    if text and (not cells or cells[-1] != text):  # merged cells repeat their text
                        cells.append(text)
                if cells:
                    lines.append(" | ".join(cells))
    return "\n".join(lines)


_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)


def _heading_before(text: str, position: int) -> str | None:
    """The closest Markdown heading above ``position``, so a chunk keeps its section context."""
    found = None
    for match in _HEADING.finditer(text, 0, position):
        found = match.group(1)
    return found


def chunk_pages(
    pages: list[Page],
    *,
    document_id: str,
    source: str,
    chunk_size: int,
    chunk_overlap: int,
    extra_metadata: dict | None = None,
) -> list[Document]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n## ", "\n### ", "\n\n", "\n", ". ", " ", ""],
    )
    # Split the whole document at once so a passage that runs over a page break stays in one chunk.
    # Each chunk is attributed to the page where it starts.
    texts = [(page.text, page.page) for page in pages if page.text.strip()]
    full = "\n\n".join(text for text, _ in texts)
    page_starts: list[tuple[int, int | None]] = []
    offset = 0
    for text, page_number in texts:
        page_starts.append((offset, page_number))
        offset += len(text) + 2

    def page_at(position: int) -> int | None:
        found = None
        for page_start, page_number in page_starts:
            if page_start > position:
                break
            found = page_number
        return found

    chunks: list[Document] = []
    cursor = 0
    for piece in splitter.split_text(full):
        start = full.find(piece, cursor)
        if start >= 0:
            cursor = start + 1
        position = max(start, 0)
        section = _heading_before(full, position + 1)
        # Prefix the section title so "limits" in the "Expenses" section isn't just "limits".
        if section and section not in piece:
            piece = f"{section}\n{piece}"
        chunks.append(
            Document(
                page_content=piece,
                metadata={
                    "document_id": document_id,
                    "source": source,
                    "page": page_at(position),
                    "section": section,
                    "chunk_index": len(chunks),
                    **(extra_metadata or {}),
                },
            )
        )
    return chunks
