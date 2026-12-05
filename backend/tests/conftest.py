"""Shared fixtures. Everything runs offline: fake model, keyword embeddings, in-memory Qdrant, SQLite."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

SAMPLE_DOCS = Path(__file__).resolve().parents[2] / "sample_docs"


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "_env_file": None,
        "llm_provider": "fake",
        "qdrant_url": ":memory:",
        "database_url": f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        "embedding_dim": 64,
        "jwt_secret": "test-secret-that-is-at-least-32-bytes-long",
        "langfuse_public_key": None,
        "langfuse_secret_key": None,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def settings(tmp_path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def register(client: TestClient, email: str = "alice@example.com", password: str = "correct-horse") -> dict:
    """Create a user and return Authorization headers for them."""
    response = client.post("/api/auth/register", json={"email": email, "password": password})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def alice(client) -> dict:
    return register(client, "alice@example.com")


@pytest.fixture
def bob(client) -> dict:
    return register(client, "bob@example.com")


def upload(
    client: TestClient, headers: dict, paths: list[Path] | None = None, visibility: str = "private"
) -> list[dict]:
    """Upload files and return their records once background indexing has finished."""
    paths = paths or sorted(SAMPLE_DOCS.glob("*.md"))
    files = [("files", (p.name, p.read_bytes(), "text/markdown")) for p in paths]
    response = client.post("/api/documents", files=files, data={"visibility": visibility}, headers=headers)
    assert response.status_code == 202, response.text
    # TestClient runs background tasks before returning, so indexing is already done here.
    ids = {d["id"] for d in response.json()}
    return [d for d in client.get("/api/documents", headers=headers).json() if d["id"] in ids]


def parse_sse(text: str) -> list[dict]:
    return [json.loads(line[len("data: "):]) for line in text.splitlines() if line.startswith("data: ")]
