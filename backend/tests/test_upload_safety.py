"""Uploads are checked by content, not just by file name, and decompression bombs are refused."""

import io
import zipfile

import pytest

from app.rag.loader import MAX_ZIP_RATIO, UnsupportedFileError, extract_pages, validate_upload
from tests.conftest import register


def docx_bytes(extra: dict[str, bytes] | None = None, with_document=True) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        if with_document:
            z.writestr("word/document.xml", "<w:document/>")
        for name, content in (extra or {}).items():
            z.writestr(name, content)
    return buffer.getvalue()


def check(name: str, data: bytes) -> None:
    validate_upload(name, io.BytesIO(data))


def test_ordinary_files_pass():
    check("a.txt", b"hello world")
    check("a.md", b"# Title\ntext")
    check("a.pdf", b"%PDF-1.7\n...")
    check("a.docx", docx_bytes())


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("report.pdf", b"MZ\x90\x00 an executable pretending to be a pdf", "not a PDF"),
        ("report.docx", b"%PDF-1.7 a pdf renamed to docx", "not a Word"),
        ("report.docx", b"PK\x03\x04 truncated nonsense", "damaged"),
        ("notes.txt", b"abc\x00\x01\x02binary", "binary"),
        ("report.docx", docx_bytes(with_document=False, extra={"other.txt": b"x"}), "not a Word"),
    ],
)
def test_mismatched_or_broken_files_are_rejected(name, data, message):
    with pytest.raises(UnsupportedFileError, match=message):
        check(name, data)


def test_a_zip_bomb_is_refused_before_it_is_unpacked():
    bomb = docx_bytes(extra={"word/media/big.bin": b"\0" * (50 * 1024 * 1024)})  # ~50 KB packed, 50 MB unpacked
    assert len(bomb) < 200 * 1024
    assert 50 * 1024 * 1024 / len(bomb) > MAX_ZIP_RATIO
    with pytest.raises(UnsupportedFileError, match="unreasonable"):
        check("bomb.docx", bomb)


def test_a_file_with_thousands_of_entries_is_refused():
    many = docx_bytes(extra={f"f{i}.txt": b"x" for i in range(5100)})
    with pytest.raises(UnsupportedFileError, match="unreasonable"):
        check("many.docx", many)


def test_extract_pages_also_validates(tmp_path):
    with pytest.raises(UnsupportedFileError):
        extract_pages("fake.pdf", b"not a pdf at all")


def test_upload_route_rejects_a_disguised_file_without_leaving_it_behind(client, alice):
    files = [("files", ("report.pdf", b"MZ\x90\x00 not really a pdf", "application/pdf"))]
    r = client.post("/api/documents", files=files, headers=alice)
    assert r.status_code == 415 and "not a PDF" in r.json()["detail"]
    assert client.get("/api/documents", headers=alice).json() == []


def test_one_bad_file_rejects_the_whole_upload(client, alice):
    files = [
        ("files", ("good.txt", b"Employees get 20 days of paid leave.", "text/plain")),
        ("files", ("bad.docx", b"%PDF- wrong", "application/octet-stream")),
    ]
    assert client.post("/api/documents", files=files, headers=alice).status_code == 415
    assert client.get("/api/documents", headers=alice).json() == []


def test_a_real_text_upload_still_works(client, alice):
    files = [("files", ("good.txt", b"Employees get 20 days of paid leave.", "text/plain"))]
    assert client.post("/api/documents", files=files, headers=alice).status_code == 202
    assert register  # fixture import kept for parity with other test modules
