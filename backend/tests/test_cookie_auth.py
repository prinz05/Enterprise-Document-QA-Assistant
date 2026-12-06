"""The web app signs in with an HttpOnly cookie: no token in JavaScript-readable storage, and no cross-site forgery."""

from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE
from app.main import create_app
from tests.conftest import browser_mode, make_settings

CREDENTIALS = {"email": "alice@example.com", "password": "correct-horse"}
AJAX = {"X-Requested-With": "docqa"}


def browser(tmp_path, **settings) -> TestClient:
    return browser_mode(TestClient(create_app(make_settings(tmp_path, **settings))))


def sign_up(c):
    return c.post("/api/auth/register", json=CREDENTIALS)


def test_signing_in_sets_an_httponly_samesite_cookie(tmp_path):
    with browser(tmp_path) as c:
        r = sign_up(c)
        assert r.status_code == 201 and r.json()["access_token"]
        header = r.headers["set-cookie"].lower()
        assert f"{SESSION_COOKIE}=" in header
        assert "httponly" in header and "samesite=lax" in header and "path=/api" in header
        assert "secure" not in header  # served over plain http in this test


def test_cookie_is_secure_when_served_over_https(tmp_path):
    with browser(tmp_path, app_base_url="https://docs.example.com") as c:
        assert "secure" in sign_up(c).headers["set-cookie"].lower()


def test_the_cookie_alone_signs_you_in_for_reads(tmp_path):
    with browser(tmp_path) as c:
        sign_up(c)
        me = c.get("/api/auth/me")  # no Authorization header, only the cookie
        assert me.status_code == 200 and me.json()["email"] == "alice@example.com"


def test_cookie_requests_that_change_data_need_the_csrf_header(tmp_path):
    with browser(tmp_path) as c:
        sign_up(c)
        forged = c.post("/api/auth/logout-all")  # what another website's form could send
        assert forged.status_code == 403 and "X-Requested-With" in forged.json()["detail"]
        assert c.get("/api/auth/me").status_code == 200  # and nothing happened
        allowed = c.post("/api/auth/logout-all", headers=AJAX)
        assert allowed.status_code == 204


def test_bearer_tokens_need_no_csrf_header(client):
    token = sign_up(client).json()["access_token"]
    r = client.post("/api/auth/logout-all", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 204  # API clients are not browsers and cannot be forged cross-site


def test_logout_clears_the_cookie(tmp_path):
    with browser(tmp_path) as c:
        sign_up(c)
        r = c.post("/api/auth/logout")
        assert r.status_code == 204 and f'{SESSION_COOKIE}=""' in r.headers["set-cookie"]
        assert c.get("/api/auth/me").status_code == 401


def test_sign_out_everywhere_also_clears_the_cookie(tmp_path):
    with browser(tmp_path) as c:
        sign_up(c)
        r = c.post("/api/auth/logout-all", headers=AJAX)
        assert f'{SESSION_COOKIE}=""' in r.headers["set-cookie"]
        assert c.get("/api/auth/me").status_code == 401


def test_a_bad_cookie_is_just_signed_out(tmp_path):
    with browser(tmp_path) as c:
        c.cookies.set(SESSION_COOKIE, "garbage", path="/api")
        assert c.get("/api/auth/me").status_code == 401


def test_login_and_password_change_refresh_the_cookie(tmp_path):
    with browser(tmp_path) as c:
        sign_up(c)
        c.post("/api/auth/logout")
        assert c.post("/api/auth/login", json=CREDENTIALS).headers["set-cookie"].startswith(SESSION_COOKIE)
        changed = c.post(
            "/api/auth/change-password",
            json={"current_password": "correct-horse", "new_password": "a-brand-new-pass"},
            headers=AJAX,
        )
        assert changed.status_code == 200 and SESSION_COOKIE in changed.headers["set-cookie"]
        assert c.get("/api/auth/me").status_code == 200  # the fresh cookie replaced the old one


def test_cors_allows_credentials_for_listed_origins_only(tmp_path):
    with browser(tmp_path) as c:
        ok = c.options(
            "/api/auth/me",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
        )
        assert ok.headers.get("access-control-allow-credentials") == "true"
        evil = c.options(
            "/api/auth/me",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        assert "access-control-allow-origin" not in evil.headers
