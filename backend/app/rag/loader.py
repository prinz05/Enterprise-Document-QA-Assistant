"""Parse uploaded files into page-level text, then chunk them for indexing."""

import io
import re
from dataclasses import dataclass
from pathlib import PurePath

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".markdown", ".docx"}


class UnsupportedFileError(ValueError):
    pass


@dataclass
class Page:
    text: str
    page: int | None


def extract_pages(filename: str, data: bytes) -> list[Page]:
    ext = PurePath(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return [Page(p.extract_text() or "", i + 1) for i, p in enumerate(reader.pages)]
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
                cells = []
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
    chunks: list[Document] = []
    for page in pages:
        if not page.text.strip():
            continue
        cursor = 0
        for piece in splitter.split_text(page.text):
            start = page.text.find(piece, cursor)
            if start >= 0:
                cursor = start + 1
            section = _heading_before(page.text, max(start, 0) + 1)
            # Prefix the section title so "limits" in the "Expenses" section isn't just "limits".
            if section and section not in piece:
                piece = f"{section}\n{piece}"
            chunks.append(
                Document(
                    page_content=piece,
                    metadata={
                        "document_id": document_id,
                        "source": source,
                        "page": page.page,
                        "section": section,
                        "chunk_index": len(chunks),
                        **(extra_metadata or {}),
                    },
                )
            )
    return chunks
