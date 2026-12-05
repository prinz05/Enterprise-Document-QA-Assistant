"""Background ingestion, document access control and sharing."""

import asyncio

from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.conftest import SAMPLE_DOCS, make_settings, register, upload

HANDBOOK = SAMPLE_DOCS / "employee_handbook.md"
SECURITY = SAMPLE_DOCS / "it_security_policy.md"


def ask(client, headers, question):
    return client.post("/api/chat", json={"question": question}, headers=headers).json()


def test_upload_is_accepted_then_indexed_in_background(client, alice):
    response = client.post(
        "/api/documents",
        files=[("files", (HANDBOOK.name, HANDBOOK.read_bytes(), "text/markdown"))],
        headers=alice,
    )
    assert response.status_code == 202
    accepted = response.json()[0]
    assert accepted["status"] == "processing"  # returned before indexing ran
    assert accepted["visibility"] == "private"

    [doc] = client.get("/api/documents", headers=alice).json()
    assert doc["status"] == "ready"
    assert doc["num_chunks"] > 0
    assert doc["owner_email"] == "alice@example.com"


def test_rejects_unsupported_file(client, alice):
    response = client.post(
        "/api/documents", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))], headers=alice
    )
    assert response.status_code == 415
    assert client.get("/api/documents", headers=alice).json() == []


def test_unreadable_file_is_marked_failed(client, alice):
    response = client.post(
        "/api/documents", files=[("files", ("empty.txt", b"   \n  ", "text/plain"))], headers=alice
    )
    assert response.status_code == 202
    [doc] = client.get("/api/documents", headers=alice).json()
    assert doc["status"] == "failed"
    assert "No extractable text" in doc["error"]


def test_private_documents_are_invisible_to_other_users(client, alice, bob):
    upload(client, alice, [SECURITY])

    assert client.get("/api/documents", headers=bob).json() == []
    answer = ask(client, bob, "What is the minimum password length?")
    assert answer["citations"] == []  # Bob's search cannot reach Alice's private document

    assert ask(client, alice, "What is the minimum password length?")["citations"]


def test_sharing_makes_a_document_searchable_for_everyone(client, alice, bob):
    [doc] = upload(client, alice, [SECURITY])
    response = client.patch(f"/api/documents/{doc['id']}", json={"visibility": "shared"}, headers=alice)
    assert response.status_code == 200
    assert response.json()["visibility"] == "shared"

    [seen] = client.get("/api/documents", headers=bob).json()
    assert seen["owner_email"] == "alice@example.com"
    assert "14 characters" in ask(client, bob, "What is the minimum password length?")["answer"]

    client.patch(f"/api/documents/{doc['id']}", json={"visibility": "private"}, headers=alice)
    assert ask(client, bob, "What is the minimum password length?")["citations"] == []


def test_upload_as_shared(client, alice, bob):
    upload(client, alice, [HANDBOOK], visibility="shared")
    assert ask(client, bob, "How many PTO days can I carry over?")["citations"]


def test_only_the_owner_can_change_or_delete_a_document(client, alice, bob):
    [doc] = upload(client, alice, [HANDBOOK], visibility="shared")
    assert client.patch(f"/api/documents/{doc['id']}", json={"visibility": "private"}, headers=bob).status_code == 404
    assert client.delete(f"/api/documents/{doc['id']}", headers=bob).status_code == 404
    assert client.delete(f"/api/documents/{doc['id']}", headers=alice).status_code == 204
    assert ask(client, alice, "How many PTO days can I carry over?")["citations"] == []


def test_documents_interrupted_by_a_restart_are_marked_failed(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as c:
        headers = register(c)
        user_id = c.get("/api/auth/me", headers=headers).json()["id"]

    async def insert_stuck_document():
        engine = db.make_engine(settings.database_url)
        async with db.make_sessionmaker(engine)() as session:
            session.add(db.Document(owner_id=user_id, filename="big.pdf", status="processing"))
            await session.commit()
        await engine.dispose()

    asyncio.run(insert_stuck_document())
    with TestClient(create_app(settings)) as c:
        [doc] = c.get("/api/documents", headers=headers).json()
        assert doc["status"] == "failed"
        assert "restarted" in doc["error"]
