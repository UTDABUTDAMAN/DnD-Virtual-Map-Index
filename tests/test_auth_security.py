from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from unittest.mock import patch

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from starlette.websockets import WebSocketDisconnect

from project import create_app
from project.auth.rate_limit import auth_rate_limiter
from project.auth.security import decode_access_token
from project.config import settings
from project.database import Base, get_db, make_engine


@pytest.fixture
def client(tmp_path: Path):
    auth_rate_limiter.clear_all()
    db_path = tmp_path / "test_security.db"
    upload_dir = tmp_path / "uploads"
    engine = make_engine(f"sqlite:///{db_path}")
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    app = create_app(upload_folder=str(upload_dir))

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client

    auth_rate_limiter.clear_all()
    app.dependency_overrides.clear()
    engine.dispose()


def _get_set_cookie_headers(response, cookie_name: str) -> list[str]:
    return [
        header
        for header in response.headers.get_list("set-cookie")
        if header.startswith(f"{cookie_name}=")
    ]


def _register_user(client: TestClient, username: str, email: str, password: str = "password123"):
    page = client.get("/register")
    csrf = client.cookies.get(settings.CSRF_COOKIE_NAME) or ""
    assert page.status_code == 200
    return client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "username": username,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
        follow_redirects=False,
    )


def test_register_sets_hardened_cookie_attributes(client: TestClient):
    with patch.object(settings, "COOKIE_SECURE", True):
        client.get("/register")
        csrf = client.cookies.get("__Host-csrf_token") or ""
        res = client.post(
            "/register",
            data={
                "csrf_token": csrf,
                "username": "secuser",
                "email": "secuser@example.com",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=False,
        )

    assert res.status_code == 303
    assert settings.ACCESS_TOKEN_COOKIE_NAME == "access_token"
    with patch.object(settings, "COOKIE_SECURE", True):
        assert settings.ACCESS_TOKEN_COOKIE_NAME == "__Host-access_token"

    cookie_headers = _get_set_cookie_headers(res, "__Host-access_token")
    assert len(cookie_headers) == 1
    cookie_header = cookie_headers[0].lower()
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    assert "secure" in cookie_header
    assert "path=/" in cookie_header
    assert f"max-age={settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60}" in cookie_header


def test_logout_requires_post_and_clears_cookie_with_matching_flags(client: TestClient):
    get_res = client.get("/logout", follow_redirects=False)
    assert get_res.status_code == 405

    with patch.object(settings, "COOKIE_SECURE", True):
        client.get("/register")
        csrf = client.cookies.get("__Host-csrf_token") or ""
        client.post(
            "/register",
            data={
                "csrf_token": csrf,
                "username": "logoutuser",
                "email": "logoutuser@example.com",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=False,
        )
        post_res = client.post(
            "/logout",
            headers={"X-CSRF-Token": csrf},
            follow_redirects=False,
        )
        assert post_res.status_code == 303
        cookie_headers = _get_set_cookie_headers(post_res, "__Host-access_token")

    assert len(cookie_headers) == 1
    cookie_header = cookie_headers[0].lower()
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    assert "secure" in cookie_header
    assert "max-age=0" in cookie_header


@pytest.mark.parametrize("missing_claim", ["exp", "sub", "iat", "tv", "jti"])
def test_decode_access_token_rejects_missing_required_claims(missing_claim: str):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": "1",
        "username": "alice",
        "tv": 1,
        "jti": "test-jti-value",
        "iat": now,
        "exp": now + timedelta(minutes=15),
    }
    del payload[missing_claim]
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    assert decode_access_token(token) is None


def test_logout_revokes_current_session_or_all_sessions_explicitly(client: TestClient):
    assert _register_user(client, "revokeuser", "revokeuser@example.com").status_code == 303
    first_cookie = client.cookies.get(settings.ACCESS_TOKEN_COOKIE_NAME)
    assert first_cookie

    other_token_res = client.post(
        "/auth/token",
        data={"username": "revokeuser", "password": "password123"},
    )
    assert other_token_res.status_code == 200
    other_bearer = other_token_res.json()["access_token"]

    # Default POST /logout revokes only the current browser session's jti
    csrf = client.cookies.get(settings.CSRF_COOKIE_NAME) or ""
    assert client.post("/logout", headers={"X-CSRF-Token": csrf}, follow_redirects=False).status_code == 303
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {first_cookie}"}).status_code == 401
    # Other device's Bearer token remains valid
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {other_bearer}"}).status_code == 200

    # Explicit ?everywhere=true revokes all remaining sessions via token_version
    assert client.post(
        "/logout?everywhere=true",
        headers={"Authorization": f"Bearer {other_bearer}"},
        follow_redirects=False,
    ).status_code == 303
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {other_bearer}"}).status_code == 401

    new_token_res = client.post(
        "/auth/token",
        data={"username": "revokeuser", "password": "password123"},
    )
    assert new_token_res.status_code == 200
    new_bearer = new_token_res.json()["access_token"]
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {new_bearer}"}).status_code == 200


def test_login_and_register_require_csrf_even_without_auth_cookie(client: TestClient):
    login_page = client.get("/login")
    register_page = client.get("/register")
    assert 'name="csrf_token"' in login_page.text
    assert 'name="csrf_token"' in register_page.text

    # Without CSRF token, both pre-auth POSTs are rejected
    assert client.post(
        "/register",
        data={
            "username": "nocsrf",
            "email": "nocsrf@example.com",
            "password": "password123",
            "confirm_password": "password123",
        },
        follow_redirects=False,
    ).status_code == 403

    assert client.post(
        "/login",
        data={"identifier": "nocsrf", "password": "password123"},
        follow_redirects=False,
    ).status_code == 403


def test_csrf_blocks_cookie_mutations_without_matching_token(client: TestClient):
    assert _register_user(client, "csrfuser", "csrfuser@example.com").status_code == 303
    csrf_cookie = client.cookies.get(settings.CSRF_COOKIE_NAME)
    assert csrf_cookie

    assert client.post(
        "/campaigns/create",
        data={"name": "Blocked Campaign"},
        follow_redirects=False,
    ).status_code == 403

    assert client.post(
        "/campaigns/create",
        data={"name": "Blocked Campaign", "csrf_token": "wrong-token"},
        follow_redirects=False,
    ).status_code == 403

    assert client.post(
        "/campaigns/create",
        data={"name": "Form CSRF Campaign", "csrf_token": csrf_cookie},
        follow_redirects=False,
    ).status_code == 303

    assert client.post(
        "/campaigns/create",
        data={"name": "Header CSRF Campaign"},
        headers={"X-CSRF-Token": csrf_cookie},
        follow_redirects=False,
    ).status_code == 303


def test_csrf_exempts_bearer_authenticated_requests(client: TestClient):
    assert _register_user(client, "beareruser", "beareruser@example.com").status_code == 303
    token_res = client.post(
        "/auth/token",
        data={"username": "beareruser", "password": "password123"},
    )
    bearer = token_res.json()["access_token"]

    res = client.post(
        "/campaigns/create",
        data={"name": "Bearer Campaign"},
        headers={"Authorization": f"Bearer {bearer}"},
        follow_redirects=False,
    )
    assert res.status_code == 303


def test_security_headers_and_nonce_csp_without_unsafe_inline_scripts(client: TestClient):
    with patch.object(settings, "COOKIE_SECURE", True):
        res = client.get("/login")

    assert res.status_code == 200
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert res.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

    csp = res.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    script_src = next(part for part in csp.split(";") if part.strip().startswith("script-src"))
    assert "'unsafe-inline'" not in script_src
    assert re.search(r"'nonce-[A-Za-z0-9_-]+'", script_src)


def test_websocket_rejects_query_token_and_untrusted_origin(client: TestClient):
    assert _register_user(client, "wsuser", "wsuser@example.com").status_code == 303
    token_res = client.post("/auth/token", data={"username": "wsuser", "password": "password123"})
    bearer = token_res.json()["access_token"]

    # Untrusted Origin rejected
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/maps/1", headers={"Origin": "https://evil.example"}):
            pass
    assert exc_info.value.code == 1008

    # Query-string token without cookie rejected
    client.cookies.clear()
    with pytest.raises(WebSocketDisconnect) as exc_info2:
        with client.websocket_connect(f"/ws/maps/1?token={bearer}"):
            pass
    assert exc_info2.value.code == 1008


def test_login_and_token_endpoints_rate_limited(client: TestClient):
    assert _register_user(client, "ratelimituser", "ratelimit@example.com").status_code == 303
    csrf = client.cookies.get(settings.CSRF_COOKIE_NAME) or ""

    with (
        patch.object(settings, "LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 2),
        patch.object(settings, "LOGIN_RATE_LIMIT_WINDOW_SECONDS", 60),
    ):
        for _ in range(2):
            res = client.post(
                "/login",
                data={"csrf_token": csrf, "identifier": "ratelimituser", "password": "wrong"},
                follow_redirects=False,
            )
            assert res.status_code == 401

        throttled_login = client.post(
            "/login",
            data={"csrf_token": csrf, "identifier": "ratelimituser", "password": "wrong"},
            follow_redirects=False,
        )
        assert throttled_login.status_code == 429
        assert "retry-after" in throttled_login.headers

        throttled_token = client.post(
            "/auth/token",
            data={"username": "ratelimituser", "password": "wrong"},
        )
        assert throttled_token.status_code == 429
        assert "retry-after" in throttled_token.headers


def test_validate_security_settings_enforces_production_and_ttl_rules(tmp_path: Path):
    strong_key = "A9!xK2#mP7$qL4^vR8*zW1&nB5@cF3+j"

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "0123456789abcdef" * 4),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "0123456789abcdefghijklmnopqrstuvwxyz"),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "COOKIE_SECURE", True),
        patch.dict("os.environ", {"ACCESS_TOKEN_COOKIE_NAME": "insecure_override"}),
    ):
        with pytest.raises(RuntimeError, match="ACCESS_TOKEN_COOKIE_NAME"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", strong_key),
    ):
        app = create_app(upload_folder=str(tmp_path / "uploads"))
        assert app is not None

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "dev-secret-key-change-in-production"),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "0123456789abcdef" * 4),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "0123456789abcdefghijklmnopqrstuvwxyz"),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "COOKIE_SECURE", True),
        patch.dict("os.environ", {"ACCESS_TOKEN_COOKIE_NAME": "insecure_override"}),
    ):
        with pytest.raises(RuntimeError, match="ACCESS_TOKEN_COOKIE_NAME"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", strong_key),
    ):
        app = create_app(upload_folder=str(tmp_path / "uploads"))
        assert app is not None

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "a" * 40),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "0123456789abcdef" * 4),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", "0123456789abcdefghijklmnopqrstuvwxyz"),
    ):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "COOKIE_SECURE", True),
        patch.dict("os.environ", {"ACCESS_TOKEN_COOKIE_NAME": "insecure_override"}),
    ):
        with pytest.raises(RuntimeError, match="ACCESS_TOKEN_COOKIE_NAME"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", True),
        patch.object(settings, "SECRET_KEY", strong_key),
    ):
        app = create_app(upload_folder=str(tmp_path / "uploads"))
        assert app is not None

    with (
        patch.object(settings, "APP_ENV", "production"),
        patch.object(settings, "COOKIE_SECURE", False),
        patch.object(settings, "SECRET_KEY", strong_key),
    ):
        with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with patch.object(settings, "JWT_ALGORITHM", "none"):
        with pytest.raises(RuntimeError, match="JWT_ALGORITHM"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with patch.object(settings, "ACCESS_TOKEN_EXPIRE_MINUTES", 0):
        with pytest.raises(RuntimeError, match="ACCESS_TOKEN_EXPIRE_MINUTES"):
            create_app(upload_folder=str(tmp_path / "uploads"))

    with patch.object(settings, "ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 48):
        with pytest.raises(RuntimeError, match="ACCESS_TOKEN_EXPIRE_MINUTES"):
            create_app(upload_folder=str(tmp_path / "uploads"))


def test_default_url_redirects_and_browser_fallback(client: TestClient):
    # Unauthenticated unknown HTML route -> /login
    anon_unknown = client.get(
        "/nonexistent-page",
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert anon_unknown.status_code == 303
    assert anon_unknown.headers["location"].endswith("/login")

    assert _register_user(client, "navuser", "navuser@example.com").status_code == 303

    # Authenticated root -> /dashboard
    root_res = client.get("/", follow_redirects=False)
    assert root_res.status_code == 303
    assert root_res.headers["location"].endswith("/dashboard")

    # Authenticated unknown or missing HTML route -> /dashboard with flash
    auth_missing = client.get(
        "/maps/999999",
        headers={"Accept": "text/html"},
        follow_redirects=False,
    )
    assert auth_missing.status_code == 303
    assert auth_missing.headers["location"].endswith("/dashboard")

    # Non-browser API request still receives 404 JSON
    api_missing = client.get("/maps/999999", headers={"Accept": "application/json"})
    assert api_missing.status_code == 404
