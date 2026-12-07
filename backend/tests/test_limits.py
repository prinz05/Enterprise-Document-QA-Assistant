"""Per-user limits, the daily token budget, invitations and the email domain allowlist."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app
from tests.conftest import make_settings, register, upload
from tests.linkhelp import issue_token

ADMIN = ("boss@example.com", "admin-password-1")


def app_client(tmp_path, **settings) -> TestClient:
    return TestClient(create_app(make_settings(tmp_path, **settings)))


def ask(client, headers, question="How many PTO days?"):
    return client.post("/api/chat", json={"question": question}, headers=headers)


# ---- per-user rate limits ------------------------------------------------
def test_chat_is_limited_per_user_not_per_ip(tmp_path):
    with app_client(tmp_path, chat_rate_limit_per_minute=2) as c:
        alice, bob = register(c, "alice@example.com"), register(c, "bob@example.com")
        assert [ask(c, alice).status_code for _ in range(3)] == [200, 200, 429]
        assert ask(c, bob).status_code == 200  # same IP, different user: unaffected
        limited = ask(c, alice)
        assert "too quickly" in limited.json()["detail"] and "retry-after" in limited.headers


def test_streaming_chat_shares_the_limit(tmp_path):
    with app_client(tmp_path, chat_rate_limit_per_minute=1) as c:
        alice = register(c)
        assert ask(c, alice).status_code == 200
        assert c.post("/api/chat/stream", json={"question": "hi"}, headers=alice).status_code == 429


def test_uploads_are_limited_per_user(tmp_path):
    with app_client(tmp_path, upload_rate_limit_per_hour=1) as c:
        alice = register(c)
        files = [("files", ("a.txt", b"hello world", "text/plain"))]
        assert c.post("/api/documents", files=files, headers=alice).status_code == 202
        assert c.post("/api/documents", files=files, headers=alice).status_code == 429


def test_rating_answers_is_limited_per_user(tmp_path):
    with app_client(tmp_path, feedback_rate_limit_per_minute=2) as c:
        alice, bob = register(c, "alice@example.com"), register(c, "bob@example.com")
        upload(c, alice)
        message_id = ask(c, alice).json()["message_id"]

        def rate(headers, rating="up"):
            return c.put(f"/api/messages/{message_id}/feedback", json={"rating": rating}, headers=headers)

        assert [rate(alice, r).status_code for r in ("up", "down", None)] == [200, 200, 429]
        assert "too quickly" in rate(alice).json()["detail"]
        assert rate(bob).status_code == 404  # a separate allowance per user (and not bob's answer, hence 404)


def test_too_many_files_in_one_upload_are_rejected(tmp_path):
    with app_client(tmp_path, max_files_per_upload=2) as c:
        alice = register(c)
        files = [("files", (f"{i}.txt", b"hello world", "text/plain")) for i in range(3)]
        assert c.post("/api/documents", files=files, headers=alice).status_code == 413
        assert c.get("/api/documents", headers=alice).json() == []


def test_a_limit_of_zero_means_unlimited(tmp_path):
    with app_client(tmp_path, chat_rate_limit_per_minute=0) as c:
        alice = register(c)
        assert all(ask(c, alice).status_code == 200 for _ in range(5))


# ---- daily token budget --------------------------------------------------
def test_daily_token_budget_blocks_further_questions(tmp_path):
    with app_client(tmp_path, daily_token_budget_per_user=100, chat_rate_limit_per_minute=0) as c:
        alice = register(c)
        assert ask(c, alice).status_code == 200  # the offline model reports 0 tokens, so add some usage
        user_id = c.get("/api/auth/me", headers=alice).json()["id"]
        import asyncio

        async def spend(tokens):
            engine = db.make_engine(c.app.state.settings.database_url)
            async with db.make_sessionmaker(engine)() as s:
                conversation = db.Conversation(user_id=user_id, title="x")
                s.add(conversation)
                await s.flush()
                s.add(
                    db.Message(
                        conversation_id=conversation.id,
                        role="assistant",
                        content="x",
                        input_tokens=tokens,
                        output_tokens=0,
                    )
                )
                await s.commit()
            await engine.dispose()

        asyncio.run(spend(99))
        assert ask(c, alice).status_code == 200  # 99 used, budget 100
        asyncio.run(spend(5))
        blocked = ask(c, alice)
        assert blocked.status_code == 429 and "usage limit" in blocked.json()["detail"]
        assert c.post("/api/chat/stream", json={"question": "hi"}, headers=alice).status_code == 429


def test_budget_is_per_user(tmp_path):
    with app_client(tmp_path, daily_token_budget_per_user=1, chat_rate_limit_per_minute=0) as c:
        assert ask(c, register(c, "a@example.com")).status_code == 200  # nothing used yet


# ---- invitations ---------------------------------------------------------
def invite_token(client, email, hours=1):
    return issue_token(client, "invite", email, timedelta(hours=hours))


def sign_up(client, email, token=None, password="correct-horse"):
    body = {"email": email, "password": password}
    if token:
        body["invite_token"] = token
    return client.post("/api/auth/register", json=body)


def test_invitations_work_when_registration_is_closed(tmp_path):
    with app_client(tmp_path, allow_registration=False) as c:
        closed = sign_up(c, "new@example.com")
        assert closed.status_code == 403 and "invitation" in closed.json()["detail"]
        assert sign_up(c, "new@example.com", invite_token(c, "new@example.com")).status_code == 201


def test_an_invitation_only_works_for_its_own_email(tmp_path):
    with app_client(tmp_path, allow_registration=False) as c:
        r = sign_up(c, "someone-else@example.com", invite_token(c, "new@example.com"))
        assert r.status_code == 400 and "different email" in r.json()["detail"]


def test_expired_and_made_up_invitations_are_rejected(tmp_path):
    with app_client(tmp_path, allow_registration=False) as c:
        assert sign_up(c, "new@example.com", invite_token(c, "new@example.com", hours=-1)).status_code == 400
        assert sign_up(c, "new@example.com", "garbage").status_code == 400


def test_an_invitation_works_only_once(tmp_path):
    with app_client(tmp_path, allow_registration=False) as c:
        token = invite_token(c, "new@example.com")
        assert sign_up(c, "new@example.com", token).status_code == 201
        assert sign_up(c, "new@example.com", token).status_code == 400


def test_invitation_links_are_short_and_reveal_their_address(tmp_path):
    with app_client(tmp_path, allow_registration=False) as c:
        token = invite_token(c, "new@example.com")
        assert len(token) < 40
        assert c.get("/api/auth/invite", params={"token": token}).json() == {"email": "new@example.com"}
        assert c.get("/api/auth/invite", params={"token": "nope"}).status_code == 404


def test_invitations_are_not_sign_in_tokens(tmp_path):
    with app_client(tmp_path) as c:
        register(c, "alice@example.com")
        invitation = {"Authorization": f"Bearer {invite_token(c, 'alice@example.com')}"}
        assert c.get("/api/auth/me", headers=invitation).status_code == 401


def test_admins_create_invitation_links(tmp_path):
    with app_client(tmp_path, allow_registration=False, admin_email=ADMIN[0], admin_password=ADMIN[1]) as c:
        login = c.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
        admin = {"Authorization": "Bearer " + login.json()["access_token"]}
        r = c.post("/api/admin/invites", json={"email": "New@Example.com"}, headers=admin)
        assert r.status_code == 201
        body = r.json()
        assert body["email"] == "new@example.com"
        assert body["link"].startswith("http://localhost:3000/?invite=") and len(body["link"]) < 80
        token = body["link"].split("invite=")[1]
        assert sign_up(c, "new@example.com", token).status_code == 201
        assert c.post("/api/admin/invites", json={"email": "new@example.com"}, headers=admin).status_code == 409


def test_regular_users_cannot_create_invitations(client, alice):
    assert client.post("/api/admin/invites", json={"email": "x@example.com"}, headers=alice).status_code == 403


# ---- allowed domains and public config -----------------------------------
@pytest.mark.parametrize(("email", "status"), [("a@corp.com", 201), ("a@CORP.com", 201), ("a@gmail.com", 403)])
def test_only_allowed_domains_can_register(tmp_path, email, status):
    with app_client(tmp_path, allowed_email_domains=["corp.com"]) as c:
        assert sign_up(c, email).status_code == status


def test_invited_emails_are_exempt_from_the_domain_list(tmp_path):
    with app_client(tmp_path, allowed_email_domains=["corp.com"]) as c:
        assert sign_up(c, "guest@gmail.com", invite_token(c, "guest@gmail.com")).status_code == 201


def test_public_config_tells_the_login_screen_whether_sign_up_is_open(tmp_path):
    with app_client(tmp_path, allow_registration=False) as c:
        assert c.get("/api/config").json()["allow_registration"] is False
    other = tmp_path / "other"
    other.mkdir()
    with app_client(other) as c:
        assert c.get("/api/config").json()["allow_registration"] is True


def test_suggested_questions_are_for_signed_in_users_only(tmp_path):
    with app_client(tmp_path, suggested_questions=["How much leave do I get?"]) as c:
        assert c.get("/api/suggestions").status_code == 401
        token = sign_up(c, "a@example.com").json()["access_token"]
        response = c.get("/api/suggestions", headers={"Authorization": f"Bearer {token}"})
        assert response.json() == ["How much leave do I get?"]
        assert "suggested_questions" not in c.get("/api/config").json()


def test_no_questions_are_suggested_by_default(client, alice):
    assert client.get("/api/suggestions", headers=alice).json() == []


def test_limits_show_up_in_upload_helper_still_works(client, alice):
    assert len(upload(client, alice)) == 5  # default limits don't get in the way of normal use


# ---- emailed invitations ---------------------------------------------------
class RecordingMailer:
    def __init__(self, fail=False):
        self.sent: list[tuple[str, str, str]] = []
        self.fail = fail

    async def send(self, to, subject, body):
        if self.fail:
            raise OSError("mail server down")
        self.sent.append((to, subject, body))


def admin_with_mailer(c, mailer):
    c.app.state.mailer = mailer
    login = c.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    return {"Authorization": "Bearer " + login.json()["access_token"]}


def test_an_invitation_can_be_emailed_and_the_link_still_works(tmp_path):
    with app_client(tmp_path, allow_registration=False, admin_email=ADMIN[0], admin_password=ADMIN[1]) as c:
        mailer = RecordingMailer()
        admin = admin_with_mailer(c, mailer)
        r = c.post("/api/admin/invites", json={"email": "New@Example.com", "send_email": True}, headers=admin)
        assert r.status_code == 201 and r.json()["emailed"] is True
        ((to, subject, body),) = mailer.sent
        assert to == "new@example.com" and "invited" in subject.lower()
        assert r.json()["link"] in body and ADMIN[0] in body
        assert sign_up(c, "new@example.com", r.json()["link"].split("invite=")[1]).status_code == 201


def test_an_invitation_is_not_emailed_unless_asked(tmp_path):
    with app_client(tmp_path, admin_email=ADMIN[0], admin_password=ADMIN[1]) as c:
        mailer = RecordingMailer()
        admin = admin_with_mailer(c, mailer)
        r = c.post("/api/admin/invites", json={"email": "new@example.com"}, headers=admin)
        assert r.status_code == 201 and r.json()["emailed"] is False and mailer.sent == []


def test_a_mail_failure_does_not_lose_the_invitation(tmp_path):
    with app_client(tmp_path, admin_email=ADMIN[0], admin_password=ADMIN[1]) as c:
        admin = admin_with_mailer(c, RecordingMailer(fail=True))
        r = c.post("/api/admin/invites", json={"email": "new@example.com", "send_email": True}, headers=admin)
        assert r.status_code == 201 and r.json()["emailed"] is False
        assert sign_up(c, "new@example.com", r.json()["link"].split("invite=")[1]).status_code == 201


def test_no_invitation_email_when_mail_is_switched_off(tmp_path):
    with app_client(tmp_path, mail_provider="none", admin_email=ADMIN[0], admin_password=ADMIN[1]) as c:
        mailer = RecordingMailer()
        admin = admin_with_mailer(c, mailer)
        r = c.post("/api/admin/invites", json={"email": "new@example.com", "send_email": True}, headers=admin)
        assert r.status_code == 201 and r.json()["emailed"] is False and mailer.sent == []


def test_invitation_emails_to_one_address_are_limited(tmp_path):
    with app_client(tmp_path, admin_email=ADMIN[0], admin_password=ADMIN[1]) as c:
        mailer = RecordingMailer()
        admin = admin_with_mailer(c, mailer)
        body = {"email": "new@example.com", "send_email": True}
        results = [c.post("/api/admin/invites", json=body, headers=admin).json()["emailed"] for _ in range(12)]
        assert results == [True] * 10 + [False] * 2  # the shared 10-an-hour cap per address
