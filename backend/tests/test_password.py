"""Changing your own password, and how password changes end other sign-ins."""

import time

from tests.conftest import register

OLD, NEW = "correct-horse", "brand-new-pass-1"


def change(client, headers, current=OLD, new=NEW):
    return client.post(
        "/api/auth/change-password", json={"current_password": current, "new_password": new}, headers=headers
    )


def login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_change_password_end_to_end(client):
    phone = register(client, "alice@example.com")
    time.sleep(1.1)  # tokens have whole-second timestamps; make sure the change is clearly later
    laptop = {"Authorization": f"Bearer {login(client, 'alice@example.com', OLD).json()['access_token']}"}
    time.sleep(1.1)

    r = change(client, laptop)
    assert r.status_code == 200, r.text
    fresh = {"Authorization": f"Bearer {r.json()['access_token']}"}

    assert client.get("/api/auth/me", headers=fresh).status_code == 200  # this session carries on
    assert client.get("/api/auth/me", headers=laptop).status_code == 401  # every older sign-in ends
    assert client.get("/api/auth/me", headers=phone).status_code == 401
    assert login(client, "alice@example.com", OLD).status_code == 401
    assert login(client, "alice@example.com", NEW).status_code == 200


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
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.conftest import make_settings

    settings = make_settings(tmp_path, admin_email="boss@example.com", admin_password="admin-password-1")
    with TestClient(create_app(settings)) as c:
        alice = register(c, "alice@example.com")
        admin = {"Authorization": "Bearer " + login(c, "boss@example.com", "admin-password-1").json()["access_token"]}
        alice_id = c.get("/api/auth/me", headers=alice).json()["id"]
        time.sleep(1.1)
        r = c.post(f"/api/admin/users/{alice_id}/reset-password", json={"password": NEW}, headers=admin)
        assert r.status_code == 204
        assert c.get("/api/auth/me", headers=alice).status_code == 401
        assert login(c, "alice@example.com", NEW).status_code == 200


def test_token_check_handles_naive_datetimes_from_sqlite():
    from datetime import UTC, datetime

    from app.auth import issued_before_password_change

    changed = datetime(2026, 12, 6, 10, 0, 0)  # naive, as SQLite returns it
    stamp = int(changed.replace(tzinfo=UTC).timestamp())
    assert issued_before_password_change(stamp - 1, changed) is True
    assert issued_before_password_change(stamp, changed) is False
    assert issued_before_password_change(stamp + 5, changed) is False
    assert issued_before_password_change(0, None) is False
