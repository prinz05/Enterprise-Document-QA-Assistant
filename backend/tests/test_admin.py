"""Admin accounts: bootstrap, access control, user management and privacy."""

import sqlite3

import pytest
from alembic import command
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.conftest import make_settings, register, upload

ADMIN_EMAIL, ADMIN_PASSWORD = "boss@example.com", "admin-password-1"


@pytest.fixture
def admin_client(tmp_path):
    settings = make_settings(tmp_path, admin_email=ADMIN_EMAIL, admin_password=ADMIN_PASSWORD)
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def admin(admin_client) -> dict:
    r = admin_client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["is_admin"] is True
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def user_id(client, headers) -> str:
    return client.get("/api/auth/me", headers=headers).json()["id"]


# ---- bootstrap ---------------------------------------------------------
def test_admin_is_created_from_settings(admin_client, admin):
    me = admin_client.get("/api/auth/me", headers=admin).json()
    assert me["email"] == ADMIN_EMAIL and me["is_admin"] is True


def test_regular_users_are_not_admins(client, alice):
    assert client.get("/api/auth/me", headers=alice).json()["is_admin"] is False


def _is_admin_after_restart(tmp_path, **settings) -> bool:
    with TestClient(create_app(make_settings(tmp_path, **settings))) as c:
        r = c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": "original-pass"})
        assert r.status_code == 200
        return r.json()["user"]["is_admin"]


def test_existing_account_is_promoted_when_the_password_matches_and_is_kept(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as c:
        register(c, ADMIN_EMAIL, "original-pass")
    assert _is_admin_after_restart(tmp_path, admin_email=ADMIN_EMAIL, admin_password="original-pass") is True


def test_existing_account_is_not_promoted_without_its_password(tmp_path):
    """Emails aren't verified: someone else may have registered the admin's address first."""
    with TestClient(create_app(make_settings(tmp_path))) as c:
        register(c, ADMIN_EMAIL, "original-pass")
    assert _is_admin_after_restart(tmp_path, admin_email=ADMIN_EMAIL) is False
    assert _is_admin_after_restart(tmp_path, admin_email=ADMIN_EMAIL, admin_password="not-their-password") is False


def test_existing_admin_stays_admin_but_is_not_reenabled_without_the_password(admin_client, admin, tmp_path):
    """A restart with no ADMIN_PASSWORD changes nothing for an account that is already an admin."""
    me = user_id(admin_client, admin)
    other = register(admin_client, "second@example.com")
    other_id = user_id(admin_client, other)
    admin_client.patch(f"/api/admin/users/{other_id}", json={"is_admin": True}, headers=admin)
    admin_client.patch(f"/api/admin/users/{other_id}", json={"is_active": False}, headers=admin)
    assert me != other_id
    with TestClient(create_app(make_settings(tmp_path, admin_email="second@example.com"))) as c:
        r = c.post("/api/auth/login", json={"email": "second@example.com", "password": "correct-horse"})
        assert r.status_code == 403  # still disabled: the restart did not bring the account back


def test_no_admin_is_created_without_a_valid_password(tmp_path):
    with TestClient(create_app(make_settings(tmp_path, admin_email=ADMIN_EMAIL, admin_password="short"))) as c:
        r = c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": "short-but-valid-1"})
        assert r.status_code == 401  # the account was never created


# ---- access control ----------------------------------------------------
ADMIN_ROUTES = [
    ("get", "/api/admin/stats"),
    ("get", "/api/admin/users"),
    ("get", "/api/admin/documents"),
    ("patch", "/api/admin/users/x"),
    ("post", "/api/admin/users/x/reset-password"),
    ("delete", "/api/admin/users/x"),
    ("delete", "/api/admin/documents/x"),
]


@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_admin_routes_reject_anonymous_and_regular_users(client, alice, method, path):
    body = {"json": {"password": "long-enough-1"}} if method in {"patch", "post"} else {}
    assert getattr(client, method)(path, **body).status_code == 401
    assert getattr(client, method)(path, headers=alice, **body).status_code == 403


# ---- user management ---------------------------------------------------
def test_list_users_with_counts_and_stats(admin_client, admin):
    alice = register(admin_client, "alice@example.com")
    upload(admin_client, alice)
    admin_client.post("/api/chat", json={"question": "How many PTO days?"}, headers=alice)

    users = {u["email"]: u for u in admin_client.get("/api/admin/users", headers=admin).json()}
    assert users[ADMIN_EMAIL]["is_admin"] is True
    assert users["alice@example.com"]["document_count"] == 5
    assert users["alice@example.com"]["conversation_count"] == 1

    stats = admin_client.get("/api/admin/stats", headers=admin).json()
    assert stats["users"] == 2 and stats["admins"] == 1 and stats["active_users"] == 2
    assert stats["documents"] == 5 and stats["documents_ready"] == 5
    assert stats["conversations"] == 1 and stats["messages"] == 2


def test_disabled_users_cannot_sign_in_and_lose_access_immediately(admin_client, admin):
    alice = register(admin_client, "alice@example.com")
    alice_id = user_id(admin_client, alice)

    r = admin_client.patch(f"/api/admin/users/{alice_id}", json={"is_active": False}, headers=admin)
    assert r.status_code == 200 and r.json()["is_active"] is False

    assert admin_client.get("/api/auth/me", headers=alice).status_code == 401  # the old token stops working
    login = admin_client.post("/api/auth/login", json={"email": "alice@example.com", "password": "correct-horse"})
    assert login.status_code == 403

    admin_client.patch(f"/api/admin/users/{alice_id}", json={"is_active": True}, headers=admin)
    assert admin_client.get("/api/auth/me", headers=alice).status_code == 200


def test_grant_and_revoke_admin(admin_client, admin):
    alice = register(admin_client, "alice@example.com")
    alice_id = user_id(admin_client, alice)
    assert admin_client.get("/api/admin/users", headers=alice).status_code == 403

    admin_client.patch(f"/api/admin/users/{alice_id}", json={"is_admin": True}, headers=admin)
    assert admin_client.get("/api/admin/users", headers=alice).status_code == 200  # no new sign-in needed

    admin_client.patch(f"/api/admin/users/{alice_id}", json={"is_admin": False}, headers=admin)
    assert admin_client.get("/api/admin/users", headers=alice).status_code == 403


def test_admins_cannot_lock_themselves_out(admin_client, admin):
    me = user_id(admin_client, admin)
    for body in ({"is_active": False}, {"is_admin": False}):
        assert admin_client.patch(f"/api/admin/users/{me}", json=body, headers=admin).status_code == 400
    assert admin_client.delete(f"/api/admin/users/{me}", headers=admin).status_code == 400
    assert admin_client.get("/api/auth/me", headers=admin).json()["is_admin"] is True


def test_reset_password(admin_client, admin):
    register(admin_client, "alice@example.com")
    users = admin_client.get("/api/admin/users", headers=admin).json()
    alice_id = next(u["id"] for u in users if u["email"] == "alice@example.com")
    url = f"/api/admin/users/{alice_id}/reset-password"
    assert admin_client.post(url, json={"password": "short"}, headers=admin).status_code == 422
    assert admin_client.post(url, json={"password": "password123"}, headers=admin).status_code == 422  # too common

    r = admin_client.post(url, json={"password": "brand-new-pass"}, headers=admin)
    assert r.status_code == 204
    old = admin_client.post("/api/auth/login", json={"email": "alice@example.com", "password": "correct-horse"})
    new = admin_client.post("/api/auth/login", json={"email": "alice@example.com", "password": "brand-new-pass"})
    assert (old.status_code, new.status_code) == (401, 200)


def test_unknown_user_is_404(admin_client, admin):
    assert admin_client.patch("/api/admin/users/nope", json={"is_active": False}, headers=admin).status_code == 404
    assert admin_client.delete("/api/admin/users/nope", headers=admin).status_code == 404


def test_deleting_a_user_removes_their_data_and_vectors(admin_client, admin):
    alice = register(admin_client, "alice@example.com")
    bob = register(admin_client, "bob@example.com")
    upload(admin_client, alice, visibility="shared")
    admin_client.post("/api/chat", json={"question": "How many PTO days?"}, headers=alice)
    question = {"question": "What is the minimum password length?"}
    assert admin_client.post("/api/chat", json=question, headers=bob).json()["citations"]  # via Alice's shared docs

    alice_id = user_id(admin_client, alice)
    assert admin_client.delete(f"/api/admin/users/{alice_id}", headers=admin).status_code == 204

    assert admin_client.post("/api/chat", json=question, headers=bob).json()["citations"] == []  # vectors are gone
    emails = [u["email"] for u in admin_client.get("/api/admin/users", headers=admin).json()]
    assert "alice@example.com" not in emails
    stats = admin_client.get("/api/admin/stats", headers=admin).json()
    assert stats["documents"] == 0 and stats["conversations"] == 2  # Alice's chat is gone; Bob's two remain
    assert admin_client.get("/api/auth/me", headers=alice).status_code == 401


# ---- documents and privacy ---------------------------------------------
def test_admin_sees_all_document_metadata_and_can_delete(admin_client, admin):
    alice = register(admin_client, "alice@example.com")
    [doc, *_] = upload(admin_client, alice)  # private

    docs = admin_client.get("/api/admin/documents", headers=admin).json()
    assert len(docs) == 5 and all(d["owner_email"] == "alice@example.com" for d in docs)
    assert admin_client.get("/api/documents", headers=admin).json() == []  # the normal list is still per-user

    assert admin_client.delete(f"/api/admin/documents/{doc['id']}", headers=admin).status_code == 204
    assert len(admin_client.get("/api/admin/documents", headers=admin).json()) == 4
    assert admin_client.delete(f"/api/admin/documents/{doc['id']}", headers=admin).status_code == 404


def test_admins_cannot_read_other_users_chats_or_search_their_private_documents(admin_client, admin):
    alice = register(admin_client, "alice@example.com")
    upload(admin_client, alice)
    ask = {"question": "How many PTO days?"}
    conv = admin_client.post("/api/chat", json=ask, headers=alice).json()["conversation_id"]

    assert admin_client.get(f"/api/conversations/{conv}/messages", headers=admin).status_code == 404
    assert admin_client.get("/api/conversations", headers=admin).json() == []
    answer = admin_client.post("/api/chat", json=ask, headers=admin).json()
    assert answer["citations"] == []


# ---- migration ---------------------------------------------------------
def test_existing_users_become_active_non_admins_after_migrating(tmp_path):
    path = tmp_path / "old.db"
    cfg = db.alembic_config(f"sqlite+aiosqlite:///{path.as_posix()}")
    command.upgrade(cfg, "0001")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO users (id, email, password_hash, created_at) VALUES ('u1', 'o@example.com', 'x', '2026')"
        )
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT is_admin, is_active FROM users WHERE id = 'u1'").fetchone() == (0, 1)
