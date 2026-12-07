"""Email verification, forgot/reset password, and not revealing which emails have accounts."""

import asyncio
import re
import smtplib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db
from app.auth import create_token
from app.config import Settings
from app.mailer import ConsoleMailer, NullMailer, SmtpMailer, get_mailer
from app.main import create_app
from tests.conftest import make_settings, register
from tests.linkhelp import issue_token

SECRET = "test-secret-that-is-at-least-32-bytes-long"
PASSWORD = "correct-horse"


class CaptureMailer:
    def __init__(self):
        self.sent: list[tuple[str, str, str]] = []

    async def send(self, to, subject, body):
        self.sent.append((to, subject, body))

    def link(self, to, param) -> str:
        """The token from the most recent email to ``to``."""
        bodies = [b for t, _, b in self.sent if t == to]
        assert bodies, f"no email was sent to {to}"
        return re.search(rf"[?&]{param}=([\w\-]+)", bodies[-1]).group(1)


@pytest.fixture
def verifying(tmp_path):
    settings = make_settings(tmp_path, require_email_verification=True)
    with TestClient(create_app(settings)) as c:
        c.mailer = CaptureMailer()
        c.app.state.mailer = c.mailer
        yield c


@pytest.fixture
def mail(client):
    client.mailer = CaptureMailer()
    client.app.state.mailer = client.mailer
    return client


def sign_up(c, email="new@example.com", password=PASSWORD):
    return c.post("/api/auth/register", json={"email": email, "password": password})


def login(c, email="new@example.com", password=PASSWORD):
    return c.post("/api/auth/login", json={"email": email, "password": password})


# ---- verification --------------------------------------------------------
def test_sign_up_requires_verification_before_sign_in(verifying):
    r = sign_up(verifying)
    assert r.status_code == 202 and "access_token" not in r.json()
    assert len(verifying.mailer.sent) == 1 and verifying.mailer.sent[0][0] == "new@example.com"

    blocked = login(verifying)
    assert blocked.status_code == 403 and "verify" in blocked.json()["detail"]

    token = verifying.mailer.link("new@example.com", "verify")
    ok = verifying.post("/api/auth/verify-email", json={"token": token})
    assert ok.status_code == 200 and ok.json()["user"]["email"] == "new@example.com"
    assert login(verifying).status_code == 200


def test_sign_up_answers_are_identical_for_new_and_existing_emails(verifying):
    first = sign_up(verifying)
    token = verifying.mailer.link("new@example.com", "verify")
    verifying.post("/api/auth/verify-email", json={"token": token})  # the account now exists and is verified

    again = sign_up(verifying)  # same address, different password
    assert (again.status_code, again.json()) == (first.status_code, first.json())
    assert len(verifying.mailer.sent) == 1  # and nothing was emailed to the existing owner
    assert login(verifying, password="different-pass-1").status_code == 401  # the existing password is untouched


def test_verification_links_are_bound_to_the_address_and_expire(verifying):
    sign_up(verifying)
    good = verifying.mailer.link("new@example.com", "verify")
    assert len(good) < 40  # short enough to read and paste

    async def user_id():
        engine = db.make_engine(verifying.app.state.settings.database_url)
        async with db.make_sessionmaker(engine)() as s:
            found = await s.scalar(select(db.User.id).where(db.User.email == "new@example.com"))
        await engine.dispose()
        return found

    uid = asyncio.run(user_id())
    hour = timedelta(hours=1)
    bad_tokens = [
        issue_token(verifying, "verify", uid, hour, extra="someone-else@example.com"),  # wrong address
        issue_token(verifying, "verify", uid, -hour, extra="new@example.com"),  # expired
        issue_token(verifying, "reset", uid, hour, extra="new@example.com"),  # a different kind of link
        create_token(uid, SECRET, 5),  # a sign-in token
        "garbage",
    ]
    for bad in bad_tokens:
        assert verifying.post("/api/auth/verify-email", json={"token": bad}).status_code == 400
    assert login(verifying).status_code == 403  # still unverified
    # (issuing a token replaced the real link, so request a fresh one)
    verifying.post("/api/auth/resend-verification", json={"email": "new@example.com"})
    assert verifying.mailer.link("new@example.com", "verify") != good


def test_resend_verification_is_generic(verifying):
    sign_up(verifying)
    mails_before = len(verifying.mailer.sent)
    known = verifying.post("/api/auth/resend-verification", json={"email": "new@example.com"})
    unknown = verifying.post("/api/auth/resend-verification", json={"email": "nobody@example.com"})
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    assert len(verifying.mailer.sent) == mails_before + 1  # only the real, unverified account got one


def test_invited_users_do_not_need_to_verify(tmp_path):
    settings = make_settings(tmp_path, require_email_verification=True, allow_registration=False)
    with TestClient(create_app(settings)) as c:
        token = issue_token(c, "invite", "guest@example.com")
        body = {"email": "guest@example.com", "password": PASSWORD, "invite_token": token}
        r = c.post("/api/auth/register", json=body)
        assert r.status_code == 201 and r.json()["access_token"]


def test_existing_accounts_are_unaffected_when_verification_is_off(client):
    assert sign_up(client).status_code == 201  # the original, immediate behaviour
    assert sign_up(client).status_code == 409


# ---- forgot / reset password ----------------------------------------------
def test_forgot_password_is_generic_and_only_emails_real_accounts(mail):
    register(mail, "alice@example.com")
    known = mail.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    unknown = mail.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json()) == (202, known.json())
    assert [to for to, _, _ in mail.mailer.sent] == ["alice@example.com"]


def test_reset_password_end_to_end(mail):
    phone = register(mail, "alice@example.com")
    mail.post("/api/auth/forgot-password", json={"email": "Alice@Example.com"})
    token = mail.mailer.link("alice@example.com", "reset")

    r = mail.post("/api/auth/reset-password", json={"token": token, "new_password": "a-brand-new-pass"})
    assert r.status_code == 200 and r.json()["access_token"]
    assert mail.get("/api/auth/me", headers=phone).status_code == 401  # other sign-ins ended
    assert login(mail, "alice@example.com").status_code == 401
    assert login(mail, "alice@example.com", "a-brand-new-pass").status_code == 200


def test_a_reset_link_works_only_once(mail):
    register(mail, "alice@example.com")
    mail.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    token = mail.mailer.link("alice@example.com", "reset")
    first = mail.post("/api/auth/reset-password", json={"token": token, "new_password": "first-new-pass"})
    assert first.status_code == 200
    again = mail.post("/api/auth/reset-password", json={"token": token, "new_password": "second-new-pass"})
    assert again.status_code == 400 and "already used" in again.json()["detail"]


def test_other_kinds_of_token_cannot_reset_a_password(mail):
    alice = register(mail, "alice@example.com")
    uid = mail.get("/api/auth/me", headers=alice).json()["id"]
    wrong = [
        create_token(uid, SECRET, 5),
        issue_token(mail, "verify", uid, extra="alice@example.com"),
        issue_token(mail, "reset", uid, -timedelta(minutes=1), extra="whatever"),
        issue_token(mail, "reset", uid, extra="not-the-fingerprint"),
        "garbage",
    ]
    for token in wrong:
        r = mail.post("/api/auth/reset-password", json={"token": token, "new_password": "a-brand-new-pass"})
        assert r.status_code == 400, token
    assert login(mail, "alice@example.com").status_code == 200  # untouched


def test_reset_links_are_short(mail):
    register(mail, "alice@example.com")
    mail.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    assert len(mail.mailer.link("alice@example.com", "reset")) < 40


def test_reset_password_still_enforces_password_length(mail):
    register(mail, "alice@example.com")
    mail.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    token = mail.mailer.link("alice@example.com", "reset")
    assert mail.post("/api/auth/reset-password", json={"token": token, "new_password": "short"}).status_code == 422


def test_reset_password_refuses_a_weak_password_and_keeps_the_link_usable(mail):
    register(mail, "alice@example.com")
    mail.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
    token = mail.mailer.link("alice@example.com", "reset")
    assert mail.post("/api/auth/reset-password", json={"token": token, "new_password": "12345678"}).status_code == 422
    again = mail.post("/api/auth/reset-password", json={"token": token, "new_password": "a-brand-new-pass"})
    assert again.status_code == 200


def test_reset_links_are_limited_per_address(mail):
    register(mail, "alice@example.com")
    for _ in range(5):
        assert mail.post("/api/auth/forgot-password", json={"email": "alice@example.com"}).status_code == 202
    assert len(mail.mailer.sent) == 3  # the inbox is not flooded, and the caller can't tell


def test_disabled_accounts_get_no_reset_email(tmp_path):
    settings = make_settings(tmp_path, admin_email="boss@example.com", admin_password="admin-password-1")
    with TestClient(create_app(settings)) as c:
        c.mailer = CaptureMailer()
        c.app.state.mailer = c.mailer
        alice = register(c, "alice@example.com")
        alice_id = c.get("/api/auth/me", headers=alice).json()["id"]
        admin = {"Authorization": "Bearer " + login(c, "boss@example.com", "admin-password-1").json()["access_token"]}
        c.patch(f"/api/admin/users/{alice_id}", json={"is_active": False}, headers=admin)
        assert c.post("/api/auth/forgot-password", json={"email": "alice@example.com"}).status_code == 202
        assert c.mailer.sent == []


def test_reset_verifies_the_address_too(verifying):
    sign_up(verifying)
    verifying.post("/api/auth/forgot-password", json={"email": "new@example.com"})
    token = verifying.mailer.link("new@example.com", "reset")
    reset = verifying.post("/api/auth/reset-password", json={"token": token, "new_password": "a-brand-new-pass"})
    assert reset.status_code == 200
    assert login(verifying, password="a-brand-new-pass").status_code == 200  # no separate verification needed


# ---- the mailers ----------------------------------------------------------
def test_mailer_selection():
    assert isinstance(get_mailer(Settings(_env_file=None)), ConsoleMailer)
    assert isinstance(get_mailer(Settings(_env_file=None, mail_provider="none")), NullMailer)
    assert isinstance(get_mailer(Settings(_env_file=None, mail_provider="smtp", smtp_host="h")), SmtpMailer)
    with pytest.raises(ValueError, match="SMTP_HOST"):
        get_mailer(Settings(_env_file=None, mail_provider="smtp"))
    with pytest.raises(ValueError, match="Unknown"):
        get_mailer(Settings(_env_file=None, mail_provider="pigeon"))


def test_smtp_mailer_sends_through_the_server(monkeypatch):
    calls = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls["server"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            calls["tls"] = True

        def login(self, user, password):
            calls["login"] = (user, password)

        def send_message(self, message):
            calls["message"] = message

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    settings = Settings(
        _env_file=None,
        mail_provider="smtp",
        smtp_host="mail.example.com",
        smtp_user="u",
        smtp_password="p",
        smtp_from="app@example.com",
    )
    asyncio.run(SmtpMailer(settings).send("to@example.com", "Hello", "Body text"))
    assert calls["server"] == ("mail.example.com", 587) and calls["tls"] and calls["login"] == ("u", "p")
    message = calls["message"]
    assert (message["To"], message["From"], message["Subject"]) == ("to@example.com", "app@example.com", "Hello")


def test_an_smtp_failure_does_not_break_the_request(monkeypatch):
    class Broken:
        def __init__(self, *args, **kwargs):
            raise OSError("mail server is down")

    monkeypatch.setattr(smtplib, "SMTP", Broken)
    asyncio.run(SmtpMailer(Settings(_env_file=None, mail_provider="smtp", smtp_host="h")).send("a@b.co", "s", "b"))
