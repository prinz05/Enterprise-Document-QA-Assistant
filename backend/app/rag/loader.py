"""Parse uploaded files into page-level text, then chunk them for indexing."""

import io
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

        document = docx.Document(io.BytesIO(data))
        text = "\n".join(p.text for p in document.paragraphs)
        return [Page(text, None)]
    if ext in {".txt", ".md", ".markdown"}:
        return [Page(data.decode("utf-8", errors="replace"), None)]
    raise UnsupportedFileError(
        f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
    )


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
        for piece in splitter.split_text(page.text):
            chunks.append(
                Document(
                    page_content=piece,
                    metadata={
                        "document_id": document_id,
                        "source": source,
                        "page": page.page,
                        "chunk_index": len(chunks),
                        **(extra_metadata or {}),
                    },
                )
            )
    return chunks
