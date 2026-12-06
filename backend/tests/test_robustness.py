"""Event loop stays free while hashing, the email quota can't be exhausted by strangers, budgets, audit log."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import db
from app.api.routes import _begin_chat, _end_chat
from app.auth import ahash_password, averify_password
from app.config import Settings
from app.main import create_app
from tests.conftest import make_settings, register
from tests.linkhelp import issue_token
from tests.test_email import CaptureMailer

ADMIN = ("boss@example.com", "admin-password-1")


def count_link_tokens(client) -> int:
    async def go():
        engine = db.make_engine(client.app.state.settings.database_url)
        async with db.make_sessionmaker(engine)() as s:
            n = await s.scalar(select(func.count()).select_from(db.LinkToken))
        await engine.dispose()
        return n

    return asyncio.run(go())


def admin_client(tmp_path, **settings):
    c = TestClient(create_app(make_settings(tmp_path, admin_email=ADMIN[0], admin_password=ADMIN[1], **settings)))
    return c


def admin_headers(c):
    r = c.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    return {"Authorization": "Bearer " + r.json()["access_token"]}


# ---- hashing does not block the event loop ----------------------------------
def test_hashing_runs_off_the_event_loop():
    async def go():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.001)
                ticks += 1

        task = asyncio.create_task(ticker())
        hashed = await ahash_password("correct-horse")
        ok = await averify_password("correct-horse", hashed)
        task.cancel()
        return ticks, ok

    ticks, ok = asyncio.run(go())
    assert ok and ticks >= 5  # the loop kept running while scrypt worked


# ---- email quota -----------------------------------------------------------
def test_a_stranger_cannot_use_up_someones_reset_emails(tmp_path):
    with TestClient(create_app(make_settings(tmp_path))) as owner:
        mail = CaptureMailer()
        owner.app.state.mailer = mail
        register(owner, "victim@example.com")
        attacker = TestClient(owner.app, client=("203.0.113.9", 1234))
        for _ in range(6):
            attacker.post("/api/auth/forgot-password", json={"email": "victim@example.com"})
        assert len(mail.sent) == 3  # the attacker is capped
        owner.post("/api/auth/forgot-password", json={"email": "victim@example.com"})
        assert len(mail.sent) == 4  # the real owner still gets a link


def test_asking_for_another_link_does_not_cancel_the_first(client):
    mail = client.mailer = CaptureMailer()
    client.app.state.mailer = mail
    register(client, "alice@example.com")
    client.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    first = mail.link("alice@example.com", "reset")
    client.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    second = mail.link("alice@example.com", "reset")
    assert first != second
    done = client.post("/api/auth/reset-password", json={"token": first, "new_password": "a-brand-new-pass"})
    assert done.status_code == 200
    # using one link ends the others
    again = client.post("/api/auth/reset-password", json={"token": second, "new_password": "yet-another-pass"})
    assert again.status_code == 400


def test_expired_links_are_cleaned_up(client):
    issue_token(client, "reset", "user-a", -timedelta(hours=1), extra="x")
    assert count_link_tokens(client) == 1
    issue_token(client, "reset", "user-b", extra="x")  # issuing a new link tidies the expired one
    assert count_link_tokens(client) == 1


# ---- concurrent questions --------------------------------------------------
def fake_request():
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chat_active={})))


def test_only_a_few_questions_may_run_at_once():
    request, user = fake_request(), SimpleNamespace(id="u1")
    settings = Settings(_env_file=None, max_concurrent_chats_per_user=2)
    _begin_chat(request, user, settings)
    _begin_chat(request, user, settings)
    with pytest.raises(HTTPException) as error:
        _begin_chat(request, user, settings)
    assert error.value.status_code == 429
    _end_chat(request, user)
    _begin_chat(request, user, settings)  # a slot freed up
    _begin_chat(request, SimpleNamespace(id="u2"), settings)  # another user is unaffected


def test_a_stuck_question_does_not_lock_the_user_out_forever(monkeypatch):
    import app.api.routes as routes

    request, user = fake_request(), SimpleNamespace(id="u1")
    settings = Settings(_env_file=None, max_concurrent_chats_per_user=1)
    _begin_chat(request, user, settings)
    real = routes.time.monotonic
    monkeypatch.setattr(routes.time, "monotonic", lambda: real() + 400)  # five minutes later
    _begin_chat(request, user, settings)


def test_finished_questions_free_their_slot(tmp_path):
    settings = make_settings(tmp_path, max_concurrent_chats_per_user=1, chat_rate_limit_per_minute=0)
    with TestClient(create_app(settings)) as c:
        alice = register(c)
        for _ in range(3):
            assert c.post("/api/chat", json={"question": "How many PTO days?"}, headers=alice).status_code == 200
            assert c.post("/api/chat/stream", json={"question": "hi"}, headers=alice).status_code == 200
        user_id = c.get("/api/auth/me", headers=alice).json()["id"]
        assert c.app.state.chat_active[user_id] == []


# ---- indexing budget -------------------------------------------------------
def test_daily_indexing_budget_stops_further_uploads(tmp_path):
    with TestClient(create_app(make_settings(tmp_path, daily_indexed_chunks_per_user=1))) as c:
        alice = register(c)
        files = [("files", ("a.txt", b"Employees get 20 days of paid leave. " * 5, "text/plain"))]
        assert c.post("/api/documents", files=files, headers=alice).status_code == 202
        blocked = c.post("/api/documents", files=files, headers=alice)
        assert blocked.status_code == 429 and "indexing limit" in blocked.json()["detail"]
        assert c.post("/api/documents", files=files, headers=register(c, "bob@example.com")).status_code == 202


# ---- audit log -------------------------------------------------------------
def test_admin_actions_are_recorded(tmp_path):
    with admin_client(tmp_path) as c:
        admin = admin_headers(c)
        alice = register(c, "alice@example.com")
        alice_id = c.get("/api/auth/me", headers=alice).json()["id"]
        c.post("/api/admin/invites", json={"email": "new@example.com"}, headers=admin)
        c.patch(f"/api/admin/users/{alice_id}", json={"is_active": False}, headers=admin)
        c.post(f"/api/admin/users/{alice_id}/reset-password", json={"password": "another-pass-1"}, headers=admin)
        c.delete(f"/api/admin/users/{alice_id}", headers=admin)
        entries = c.get("/api/admin/audit", headers=admin).json()
        assert [(e["actor"], e["action"], e["target"]) for e in entries] == [
            (ADMIN[0], "deleted user and 0 document(s):", "alice@example.com"),
            (ADMIN[0], "reset password of", "alice@example.com"),
            (ADMIN[0], "disabled user", "alice@example.com"),
            (ADMIN[0], "invited", "new@example.com"),
        ]  # newest first, and it survives deleting the user
        assert "password" not in str(entries).replace("reset password of", "")


def test_only_admins_read_the_audit_log(client, alice):
    assert client.get("/api/admin/audit", headers=alice).status_code == 403


def test_deleting_a_user_removes_their_pending_links(tmp_path):
    with admin_client(tmp_path) as c:
        admin = admin_headers(c)
        alice = register(c, "alice@example.com")
        alice_id = c.get("/api/auth/me", headers=alice).json()["id"]
        issue_token(c, "reset", alice_id, extra="x")
        assert count_link_tokens(c) == 1
        c.delete(f"/api/admin/users/{alice_id}", headers=admin)
        assert count_link_tokens(c) == 0
