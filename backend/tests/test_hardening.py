"""Security and robustness: conversation ownership, rate limits, upload limits, readiness, ingestion races."""

import asyncio
import io

import docx
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from app import db, services
from app.config import Settings
from app.main import create_app
from app.rag.graph import RAGAgent
from app.rag.llm import HashingEmbeddings, OfflineChatModel
from app.rag.loader import chunk_pages, extract_pages
from app.rag.vectorstore import VectorIndex
from tests.conftest import SAMPLE_DOCS, make_settings, register, upload


def test_unknown_conversation_ids_are_rejected_not_adopted(client, alice):
    body = {"question": "hello", "conversation_id": "11111111-1111-1111-1111-111111111111"}
    assert client.post("/api/chat", json=body, headers=alice).status_code == 404
    assert client.post("/api/chat/stream", json=body, headers=alice).status_code == 404
    assert client.get("/api/conversations", headers=alice).json() == []


def test_login_is_rate_limited(tmp_path):
    settings = make_settings(tmp_path, auth_rate_limit_per_minute=3)
    with TestClient(create_app(settings)) as c:
        creds = {"email": "nobody@example.com", "password": "wrong-password"}
        codes = [c.post("/api/auth/login", json=creds).status_code for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_upload_over_the_size_limit_is_rejected(tmp_path):
    with TestClient(create_app(make_settings(tmp_path, max_upload_mb=1))) as c:
        headers = register(c)
        big = b"x" * (1024 * 1024 + 1)
        r = c.post("/api/documents", files=[("files", ("big.txt", big, "text/plain"))], headers=headers)
        assert r.status_code == 413
        assert c.get("/api/documents", headers=headers).json() == []


def test_readiness_and_request_id(client):
    r = client.get("/api/health/ready", headers={"X-Request-ID": "abc-123"})
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "ok", "vector_store": "ok"}
    assert r.headers["x-request-id"] == "abc-123"
    assert client.get("/api/health").headers["x-request-id"]  # generated when the caller sends none


def test_message_and_conversation_pagination(client, alice):
    upload(client, alice)
    conv = client.post("/api/chat", json={"question": "How many PTO days?"}, headers=alice).json()["conversation_id"]
    page = client.get(f"/api/conversations/{conv}/messages?limit=1", headers=alice).json()
    assert len(page) == 1 and page[0]["role"] == "user"
    rest = client.get(f"/api/conversations/{conv}/messages?limit=1&offset=1", headers=alice).json()
    assert [m["role"] for m in rest] == ["assistant"]
    assert client.get("/api/conversations?limit=0", headers=alice).status_code == 422


# ---- ingestion races ---------------------------------------------------
class SlowIndex(VectorIndex):
    """Pauses inside add_documents so the test can change the document mid-ingest."""

    gate: asyncio.Event
    entered: asyncio.Event

    async def add_documents(self, docs):
        self.entered.set()
        await self.gate.wait()
        return await super().add_documents(docs)


def _race(tmp_path, mutate):
    """Start ingesting a document, run ``mutate`` while it is mid-index, then let it finish."""

    async def scenario():
        settings = make_settings(tmp_path)
        engine = db.make_engine(settings.database_url)
        from app.db import Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessionmaker = db.make_sessionmaker(engine)
        index = SlowIndex(settings, HashingEmbeddings(settings.embedding_dim))
        index.gate, index.entered = asyncio.Event(), asyncio.Event()

        async with sessionmaker() as s:
            user = db.User(email="a@example.com", password_hash="x")
            s.add(user)
            await s.commit()
            [record] = await services.create_documents(
                s, owner_id=user.id, visibility="private", files=[("handbook.md", "text/markdown")]
            )
        spooled = tmp_path / "handbook.upload"
        spooled.write_bytes((SAMPLE_DOCS / "employee_handbook.md").read_bytes())
        task = asyncio.create_task(
            services.process_document(
                sessionmaker, index, settings, asyncio.Semaphore(1), document_id=record.id, path=spooled
            )
        )
        await index.entered.wait()
        async with sessionmaker() as s:
            await mutate(s, record.id)
        index.gate.set()
        await task
        async with sessionmaker() as s:
            doc = await s.get(db.Document, record.id)
        hits = await index.search("PTO days carry over", k=5, user_id=None)
        await engine.dispose()
        assert not spooled.exists(), "spooled upload must be deleted after processing"
        return doc, hits

    return asyncio.run(scenario())


def test_document_deleted_while_processing_leaves_no_vectors(tmp_path):
    async def delete(session, document_id):
        await session.delete(await session.get(db.Document, document_id))
        await session.commit()

    doc, hits = _race(tmp_path, delete)
    assert doc is None
    assert hits == []


def test_visibility_changed_while_processing_is_applied_to_the_chunks(tmp_path):
    async def share(session, document_id):
        (await session.get(db.Document, document_id)).visibility = "shared"
        await session.commit()

    doc, hits = _race(tmp_path, share)
    assert doc.status == "ready" and doc.visibility == "shared"
    assert hits and all(h.metadata["visibility"] == "shared" for h in hits)


# ---- RAG pieces --------------------------------------------------------
def test_chunks_carry_their_markdown_section():
    text = "# Policy\n\n## Expenses\n\nMeals are capped at 50 dollars per day for travel.\n\n## Leave\n\nTake 20 days."
    pages = extract_pages("p.md", text.encode())
    chunks = chunk_pages(pages, document_id="d", source="p.md", chunk_size=60, chunk_overlap=0)
    meal = next(c for c in chunks if "Meals" in c.page_content)
    assert meal.metadata["section"] == "Expenses"
    assert meal.page_content.startswith("Expenses\n")


def test_docx_tables_are_extracted_in_order():
    d = docx.Document()
    d.add_paragraph("Before table")
    table = d.add_table(rows=2, cols=2)
    for cell, text in zip(table._cells, ["Item", "Limit", "Hotel", "200 USD"], strict=True):
        cell.text = text
    d.add_paragraph("After table")
    buf = io.BytesIO()
    d.save(buf)
    [page] = extract_pages("t.docx", buf.getvalue())
    assert page.text.splitlines() == ["Before table", "Item | Limit", "Hotel | 200 USD", "After table"]


class ScriptedGrader(OfflineChatModel):
    """Grader that replies with a fixed string; counts calls."""

    reply: str = "NONE"
    calls: int = 0

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        if "TASK: RELEVANCE" in str(messages[0].content):
            self.calls += 1
            return self.reply
        return super()._call(messages, stop, run_manager, **kwargs)


def _agent(grader, **kwargs):
    s = Settings(_env_file=None, qdrant_url=":memory:", embedding_dim=64)
    index = VectorIndex(s, HashingEmbeddings(64))
    asyncio.run(
        index.add_documents(
            [Document(page_content="Employees get 25 PTO days.", metadata={"document_id": "d", "source": "h.md"})]
        )
    )
    return RAGAgent(index, OfflineChatModel(), grader, max_rewrites=0, **kwargs)


def test_unparseable_grader_reply_means_nothing_relevant():
    result = asyncio.run(_agent(ScriptedGrader(reply="I am not sure")).ainvoke("How many PTO days?"))
    assert result["relevant"] == [] and result["citations"] == []


def test_confident_reranker_skips_the_grader():
    from app.rag.rerank import LexicalReranker

    grader = ScriptedGrader(reply="NONE")
    agent = _agent(grader, reranker=LexicalReranker(), skip_grading_rerank_score=0.5)
    result = asyncio.run(agent.ainvoke("How many PTO days?"))
    assert grader.calls == 0
    assert result["citations"]


# ---- upload spooling ---------------------------------------------------
def test_uploads_are_spooled_and_cleaned_up(tmp_path):
    spool = tmp_path / "spool"
    with TestClient(create_app(make_settings(tmp_path, upload_dir=str(spool), max_upload_mb=1))) as c:
        headers = register(c)
        upload(c, headers)
        assert list(spool.glob("*.upload")) == []  # deleted once indexed

        # A valid file followed by an oversized one: the whole batch is rejected and nothing is left on disk.
        ok = ("files", ("ok.txt", b"fine", "text/plain"))
        too_big = ("files", ("big.txt", b"x" * (1024 * 1024 + 1), "text/plain"))
        assert c.post("/api/documents", files=[ok, too_big], headers=headers).status_code == 413
        assert list(spool.glob("*.upload")) == []
        assert all(d["filename"] != "ok.txt" for d in c.get("/api/documents", headers=headers).json())


def test_stale_spooled_files_are_removed(tmp_path):
    import os
    import time

    old, fresh = tmp_path / "old.upload", tmp_path / "fresh.upload"
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    os.utime(old, (time.time() - 48 * 3600,) * 2)
    assert services.remove_stale_uploads(tmp_path) == 1
    assert not old.exists() and fresh.exists()


# ---- pages, OCR, trace ids ---------------------------------------------
def test_a_passage_spanning_a_page_break_stays_in_one_chunk():
    from app.rag.loader import Page

    pages = [
        Page("First page ends mid sentence and the policy says employees must", 1),
        Page("report incidents within 24 hours. Second page continues here.", 2),
    ]
    chunks = chunk_pages(pages, document_id="d", source="p.pdf", chunk_size=500, chunk_overlap=0)
    assert len(chunks) == 1
    assert "must\n\nreport incidents" in chunks[0].page_content
    assert chunks[0].metadata["page"] == 1  # attributed to the page where it starts


def test_chunks_after_a_page_break_get_the_right_page():
    from app.rag.loader import Page

    pages = [Page("a" * 300, 1), Page("b" * 300, 2), Page("c" * 300, 3)]
    chunks = chunk_pages(pages, document_id="d", source="p.pdf", chunk_size=320, chunk_overlap=0)
    by_content = {c.page_content[0]: c.metadata["page"] for c in chunks if len(set(c.page_content)) == 1}
    assert by_content == {"a": 1, "b": 2, "c": 3}


def _blank_pdf_bytes() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_scanned_pdf_pages_use_ocr_only_when_enabled(monkeypatch):
    monkeypatch.setattr("app.rag.loader._ocr_pdf_page", lambda data, index: f"scanned text of page {index + 1}")
    pdf = _blank_pdf_bytes()
    assert extract_pages("scan.pdf", pdf)[0].text == ""
    assert extract_pages("scan.pdf", pdf, ocr=True)[0].text == "scanned text of page 1"


def test_ocr_without_the_packages_gives_a_clear_error(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_ocr(name, *args, **kwargs):
        if name in {"pytesseract", "pypdfium2"}:
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_ocr)
    import pytest

    with pytest.raises(ValueError, match="OCR packages are not installed"):
        extract_pages("scan.pdf", _blank_pdf_bytes(), ocr=True)


def test_trace_id_is_reported_when_tracing_is_on(client, alice, monkeypatch):
    from langchain_core.callbacks import BaseCallbackHandler

    from app import observability

    class FakeHandler(BaseCallbackHandler):
        last_trace_id = "trace-abc"

    original = observability.build_run_config

    def with_handler(*args, **kwargs):
        config, usage = original(*args, **kwargs)
        config["callbacks"].append(FakeHandler())
        return config, usage

    monkeypatch.setattr("app.services.build_run_config", with_handler)
    body = client.post("/api/chat", json={"question": "hello"}, headers=alice).json()
    assert body["trace_id"] == "trace-abc"


def test_trace_id_is_none_without_tracing(client, alice):
    assert client.post("/api/chat", json={"question": "hello"}, headers=alice).json()["trace_id"] is None
