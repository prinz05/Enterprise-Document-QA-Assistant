"""End-to-end API tests using the offline model, in-memory Qdrant and SQLite."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.rag.graph import NO_ANSWER, build_citations
from app.rag.loader import chunk_pages, extract_pages

SAMPLE_DOCS = Path(__file__).resolve().parents[2] / "sample_docs"


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        _env_file=None,
        llm_provider="fake",
        qdrant_url=":memory:",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        embedding_dim=64,
        langfuse_public_key=None,
        langfuse_secret_key=None,
    )
    with TestClient(create_app(settings)) as c:
        yield c


def upload_samples(client: TestClient) -> list[dict]:
    files = [
        ("files", (p.name, p.read_bytes(), "text/markdown")) for p in sorted(SAMPLE_DOCS.glob("*.md"))
    ]
    response = client.post("/api/documents", files=files)
    assert response.status_code == 201, response.text
    return response.json()


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_upload_and_list_documents(client):
    docs = upload_samples(client)
    assert {d["filename"] for d in docs} == {"employee_handbook.md", "it_security_policy.md"}
    assert all(d["num_chunks"] > 0 for d in docs)
    assert len(client.get("/api/documents").json()) == 2


def test_rejects_unsupported_file(client):
    response = client.post("/api/documents", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))])
    assert response.status_code == 415


def test_chat_returns_cited_answer_and_persists_history(client):
    upload_samples(client)
    first = client.post("/api/chat", json={"question": "How many PTO days do employees get?"}).json()
    assert first["citations"], first
    assert first["citations"][0]["source"].endswith(".md")
    assert first["latency_ms"] >= 0

    conv_id = first["conversation_id"]
    client.post("/api/chat", json={"question": "And sick leave?", "conversation_id": conv_id})
    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert any(c["id"] == conv_id for c in client.get("/api/conversations").json())

    assert client.delete(f"/api/conversations/{conv_id}").status_code == 204
    assert client.get(f"/api/conversations/{conv_id}/messages").status_code == 404


def test_offline_answer_quotes_the_matching_source(client):
    upload_samples(client)
    body = client.post("/api/chat", json={"question": "What is the minimum password length?"}).json()
    assert "14 characters" in body["answer"]
    assert body["citations"][0]["source"] == "it_security_policy.md"
    assert body["rewritten_query"] is None


def parse_sse(text: str) -> list[dict]:
    return [
        json.loads(line[len("data: "):])
        for line in text.splitlines()
        if line.startswith("data: ")
    ]


def test_chat_stream_sends_status_tokens_and_done(client):
    upload_samples(client)
    with client.stream("POST", "/api/chat/stream", json={"question": "What is the minimum password length?"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = parse_sse(r.read().decode())

    types = [e["type"] for e in events]
    assert types[0] == "conversation"
    assert types[-1] == "done"
    assert {"retrieve", "grade", "generate"} <= {e["step"] for e in events if e["type"] == "status"}

    tokens = [e["text"] for e in events if e["type"] == "token"]
    assert len(tokens) > 1, "answer should arrive in several chunks"
    done = events[-1]
    assert "".join(tokens) == done["answer"]
    assert "14 characters" in done["answer"]
    assert done["citations"][0]["source"] == "it_security_policy.md"

    messages = client.get(f"/api/conversations/{done['conversation_id']}/messages").json()
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["id"] == done["message_id"]


def test_chat_stream_reports_errors(client, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("bedrock down")
        yield  # pragma: no cover

    monkeypatch.setattr("app.services.chat_turn_events", boom)
    with client.stream("POST", "/api/chat/stream", json={"question": "hi"}) as r:
        events = parse_sse(r.read().decode())
    assert events[-1]["type"] == "error"
    assert "bedrock" not in events[-1]["detail"]  # internal details are not leaked


def test_offline_answer_keeps_sentences_that_wrap_lines(client):
    upload_samples(client)
    body = client.post("/api/chat", json={"question": "How do I report a phishing email?"}).json()
    assert '"Report Phishing" button' in body["answer"]


def test_chat_without_documents_abstains(client):
    body = client.post("/api/chat", json={"question": "What is the stock ticker?"}).json()
    assert body["answer"] == NO_ANSWER
    assert body["citations"] == []


def test_delete_document_removes_vectors(client):
    docs = upload_samples(client)
    for d in docs:
        assert client.delete(f"/api/documents/{d['id']}").status_code == 204
    body = client.post("/api/chat", json={"question": "How many PTO days?"}).json()
    assert body["citations"] == []


def test_chunking_keeps_metadata():
    pages = extract_pages("handbook.md", (SAMPLE_DOCS / "employee_handbook.md").read_bytes())
    chunks = chunk_pages(pages, document_id="d1", source="handbook.md", chunk_size=300, chunk_overlap=50)
    assert len(chunks) > 3
    assert all(c.metadata["document_id"] == "d1" for c in chunks)
    assert [c.metadata["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_build_citations_ignores_out_of_range_markers():
    from langchain_core.documents import Document

    docs = [Document(page_content="a", metadata={"source": "x.md"})]
    citations = build_citations("Fact [1]. Other [7].", docs)
    assert [c["index"] for c in citations] == [1]
