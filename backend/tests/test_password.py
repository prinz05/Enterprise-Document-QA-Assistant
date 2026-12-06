"""Changing your own password, signing out everywhere, and how both end other sign-ins."""

import jwt
from fastapi.testclient import TestClient

from app.auth import create_token, decode_token
from app.main import create_app
from tests.conftest import make_settings, register

OLD, NEW = "correct-horse", "brand-new-pass-1"
SECRET = "test-secret-that-is-at-least-32-bytes-long"


def change(client, headers, current=OLD, new=NEW):
    return client.post(
        "/api/auth/change-password", json={"current_password": current, "new_password": new}, headers=headers
    )


def login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def bearer(response) -> dict:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_change_password_end_to_end(client):
    phone = register(client, "alice@example.com")
    laptop = bearer(login(client, "alice@example.com", OLD))

    r = change(client, laptop)
    assert r.status_code == 200, r.text
    fresh = bearer(r)

    assert client.get("/api/auth/me", headers=fresh).status_code == 200  # this session carries on
    assert client.get("/api/auth/me", headers=laptop).status_code == 401  # every older sign-in ends
    assert client.get("/api/auth/me", headers=phone).status_code == 401
    assert login(client, "alice@example.com", OLD).status_code == 401
    assert login(client, "alice@example.com", NEW).status_code == 200


def test_a_sign_in_right_after_a_change_is_not_confused_with_an_old_one(client):
    """No clock comparison: back-to-back changes and sign-ins are told apart exactly."""
    register(client, "alice@example.com")
    first = bearer(change(client, bearer(login(client, "alice@example.com", OLD))))
    second = bearer(change(client, first, current=NEW, new="another-new-pass-2"))
    assert client.get("/api/auth/me", headers=first).status_code == 401
    assert client.get("/api/auth/me", headers=second).status_code == 200


def test_sign_out_everywhere_ends_all_sessions_including_this_one(client):
    phone = register(client, "alice@example.com")
    laptop = bearer(login(client, "alice@example.com", OLD))

    assert client.post("/api/auth/logout-all", headers=laptop).status_code == 204
    assert client.get("/api/auth/me", headers=laptop).status_code == 401
    assert client.get("/api/auth/me", headers=phone).status_code == 401
    assert login(client, "alice@example.com", OLD).status_code == 200  # signing in again is fine
    assert client.post("/api/auth/logout-all").status_code == 401


def test_wrong_current_password_is_a_400_not_a_sign_out(client, alice):
    r = change(client, alice, current="not-my-password")
    assert r.status_code == 400 and "current password" in r.json()["detail"]
    assert client.get("/api/auth/me", headers=alice).status_code == 200
    assert login(client, "alice@example.com", OLD).status_code == 200  # nothing changed


def test_new_password_rules(client, alice):
    assert change(client, alice, new="short").status_code == 422
    same = change(client, alice, new=OLD)
    assert same.status_code == 400 and "different" in same.json()["detail"]


def test_change_password_needs_sign_in(client):
    body = {"current_password": OLD, "new_password": NEW}
    assert client.post("/api/auth/change-password", json=body).status_code == 401


def test_admin_password_reset_ends_the_users_sessions(tmp_path):
    settings = make_settings(tmp_path, admin_email="boss@example.com", admin_password="admin-password-1")
    with TestClient(create_app(settings)) as c:
        alice = register(c, "alice@example.com")
        admin = bearer(login(c, "boss@example.com", "admin-password-1"))
        alice_id = c.get("/api/auth/me", headers=alice).json()["id"]
        r = c.post(f"/api/admin/users/{alice_id}/reset-password", json={"password": NEW}, headers=admin)
        assert r.status_code == 204
        assert c.get("/api/auth/me", headers=alice).status_code == 401
        assert login(c, "alice@example.com", NEW).status_code == 200


def test_tokens_carry_the_session_version_and_old_tokens_without_one_still_work(client):
    token = create_token("user-1", SECRET, 5, session_version=3)
    assert decode_token(token, SECRET) == ("user-1", 3)
    legacy = jwt.encode({"sub": "user-1", "exp": 4_000_000_000}, SECRET, algorithm="HS256")  # issued before 'sv'
    assert decode_token(legacy, SECRET) == ("user-1", 0)
    assert decode_token("garbage", SECRET) is None
