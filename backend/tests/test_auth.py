from fastapi.testclient import TestClient

from app.auth import hash_password, verify_password
from app.main import create_app
from tests.conftest import make_settings, register


def test_password_hashing_round_trip():
    stored = hash_password("s3cret-pass")
    assert stored.startswith("scrypt$")
    assert verify_password("s3cret-pass", stored)
    assert not verify_password("wrong-pass", stored)
    assert not verify_password("s3cret-pass", "garbage")
    assert hash_password("same") != hash_password("same")  # salted


def test_register_login_and_me(client):
    headers = register(client, "Carol@Example.com")
    assert client.get("/api/auth/me", headers=headers).json()["email"] == "carol@example.com"

    login = client.post("/api/auth/login", json={"email": "carol@example.com", "password": "correct-horse"})
    assert login.status_code == 200
    assert login.json()["user"]["email"] == "carol@example.com"


def test_rejects_duplicate_email_and_bad_credentials(client):
    register(client, "dave@example.com")
    dup = client.post("/api/auth/register", json={"email": "dave@example.com", "password": "another-pass"})
    assert dup.status_code == 409
    bad = client.post("/api/auth/login", json={"email": "dave@example.com", "password": "wrong-password"})
    assert bad.status_code == 401
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "whatever-123"})
    assert unknown.status_code == 401


def test_validates_registration_input(client):
    bad_email = {"email": "not-an-email", "password": "long-enough"}
    assert client.post("/api/auth/register", json=bad_email).status_code == 422
    assert client.post("/api/auth/register", json={"email": "e@example.com", "password": "short"}).status_code == 422


def test_endpoints_require_a_valid_token(client):
    for method, path in [
        ("get", "/api/documents"),
        ("get", "/api/conversations"),
        ("post", "/api/chat"),
        ("post", "/api/chat/stream"),
        ("get", "/api/auth/me"),
    ]:
        assert getattr(client, method)(path).status_code == 401, path
    bad = {"Authorization": "Bearer not-a-real-token"}
    assert client.get("/api/documents", headers=bad).status_code == 401
    assert client.get("/api/health").status_code == 200  # health stays public


def test_token_from_another_secret_is_rejected(tmp_path):
    with TestClient(create_app(make_settings(tmp_path, jwt_secret="secret-one-" + "x" * 32))) as c:
        headers = register(c)
    with TestClient(create_app(make_settings(tmp_path, jwt_secret="secret-two-" + "x" * 32))) as c:
        assert c.get("/api/auth/me", headers=headers).status_code == 401


def test_registration_can_be_disabled(tmp_path):
    with TestClient(create_app(make_settings(tmp_path, allow_registration=False))) as c:
        response = c.post("/api/auth/register", json={"email": "e@example.com", "password": "long-enough"})
        assert response.status_code == 403
