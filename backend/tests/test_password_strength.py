"""Easy-to-guess passwords are refused wherever a password is set, but never at sign-in."""

import asyncio

import pytest

from app import db
from app.auth import hash_password
from app.passwords import weakness
from tests.conftest import register

WEAK = ["password", "Password123", "12345678", "qwertyuiop", "aaaaaaaa", "abcdefgh", "87654321", "iloveyou"]
STRONG = ["correct-horse", "Tr0ub4dor&3", "blue pencil sunrise", "mkR7!xq2"]


@pytest.mark.parametrize("password", WEAK)
def test_weak_passwords_are_flagged(password):
    assert weakness(password)


@pytest.mark.parametrize("password", STRONG)
def test_reasonable_passwords_are_accepted(password):
    assert weakness(password) is None


def test_the_email_address_is_not_a_password():
    assert weakness("alice.smith99", "alice.smith99@example.com")
    assert weakness("xk9-pelican-4", "alice@example.com") is None
    assert weakness("my-alice-pass", "alice@example.com")  # contains the part before the @


def test_whitespace_and_case_do_not_hide_a_common_password():
    assert weakness("  PASSWORD  ")
    assert weakness("PassWord1")


@pytest.mark.parametrize("password", WEAK)
def test_registering_with_a_weak_password_is_a_422_with_a_reason(client, password):
    r = client.post("/api/auth/register", json={"email": "newbie@example.com", "password": password})
    assert r.status_code == 422
    assert r.json()["detail"][0]["msg"]
    assert client.post("/api/auth/login", json={"email": "newbie@example.com", "password": password}).status_code == 401


def test_registering_with_your_email_in_the_password_is_refused(client):
    r = client.post("/api/auth/register", json={"email": "jordan.lee@example.com", "password": "jordan.lee!2024"})
    assert r.status_code == 422 and "email" in r.json()["detail"][0]["msg"]


def test_changing_to_a_weak_password_is_refused(client):
    headers = register(client, password="a-good-passphrase")
    body = {"current_password": "a-good-passphrase", "new_password": "password123"}
    assert client.post("/api/auth/change-password", json=body, headers=headers).status_code == 422
    # The old password still works: the change did not happen.
    login = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "a-good-passphrase"})
    assert login.status_code == 200


def test_an_existing_weak_password_can_still_sign_in(client):
    # An account created before this rule existed has a weak password stored; signing in must not be blocked.
    async def make():
        engine = db.make_engine(client.app.state.settings.database_url)
        try:
            async with db.make_sessionmaker(engine)() as session:
                session.add(db.User(email="old@example.com", password_hash=hash_password("password")))
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(make())
    assert client.post("/api/auth/login", json={"email": "old@example.com", "password": "password"}).status_code == 200
