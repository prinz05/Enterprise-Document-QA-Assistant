"""Chat endpoints: answers, history, streaming and per-user conversations."""

from app.rag.graph import NO_ANSWER
from tests.conftest import parse_sse, upload


def test_chat_returns_cited_answer_and_persists_history(client, alice):
    upload(client, alice)
    first = client.post("/api/chat", json={"question": "How many PTO days do employees get?"}, headers=alice).json()
    assert first["citations"], first
    assert first["citations"][0]["source"].endswith(".md")

    conv_id = first["conversation_id"]
    client.post("/api/chat", json={"question": "And sick leave?", "conversation_id": conv_id}, headers=alice)
    messages = client.get(f"/api/conversations/{conv_id}/messages", headers=alice).json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert any(c["id"] == conv_id for c in client.get("/api/conversations", headers=alice).json())

    assert client.delete(f"/api/conversations/{conv_id}", headers=alice).status_code == 204
    assert client.get(f"/api/conversations/{conv_id}/messages", headers=alice).status_code == 404


def test_offline_answer_quotes_the_matching_source(client, alice):
    upload(client, alice)
    body = client.post("/api/chat", json={"question": "What is the minimum password length?"}, headers=alice).json()
    assert "14 characters" in body["answer"]
    assert body["citations"][0]["source"] == "it_security_policy.md"


def test_offline_answer_keeps_sentences_that_wrap_lines(client, alice):
    upload(client, alice)
    body = client.post("/api/chat", json={"question": "How do I report a phishing email?"}, headers=alice).json()
    assert '"Report Phishing" button' in body["answer"]


def test_chat_without_documents_abstains(client, alice):
    body = client.post("/api/chat", json={"question": "What is the stock ticker?"}, headers=alice).json()
    assert body["answer"] == NO_ANSWER
    assert body["citations"] == []


def test_conversations_are_private_to_their_user(client, alice, bob):
    upload(client, alice)
    conv_id = client.post("/api/chat", json={"question": "How many PTO days?"}, headers=alice).json()[
        "conversation_id"
    ]
    assert client.get("/api/conversations", headers=bob).json() == []
    assert client.get(f"/api/conversations/{conv_id}/messages", headers=bob).status_code == 404
    assert client.delete(f"/api/conversations/{conv_id}", headers=bob).status_code == 404
    hijack = {"question": "hi", "conversation_id": conv_id}
    assert client.post("/api/chat", json=hijack, headers=bob).status_code == 404
    assert client.post("/api/chat/stream", json=hijack, headers=bob).status_code == 404


def test_chat_stream_sends_status_tokens_and_done(client, alice):
    upload(client, alice)
    with client.stream(
        "POST", "/api/chat/stream", json={"question": "What is the minimum password length?"}, headers=alice
    ) as r:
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

    messages = client.get(f"/api/conversations/{done['conversation_id']}/messages", headers=alice).json()
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["id"] == done["message_id"]


def test_chat_stream_reports_errors(client, alice, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("bedrock down")
        yield  # pragma: no cover

    monkeypatch.setattr("app.services.chat_turn_events", boom)
    with client.stream("POST", "/api/chat/stream", json={"question": "hi"}, headers=alice) as r:
        events = parse_sse(r.read().decode())
    assert events[-1]["type"] == "error"
    assert "bedrock" not in events[-1]["detail"]  # internal details are not leaked
