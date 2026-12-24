from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from app.auth.models import AuthRateBucket, AuthSession, User
from app.auth.security import hash_password, token_digest, verify_password
from app.auth.service import AuthError, require_owner, seed_users
from app.config import Settings
from app.main import create_app
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

ORIGIN = "http://127.0.0.1:8080"
USER_EMAIL, ADMIN_EMAIL = "user@example.test", "admin@example.test"
PASSWORD = "Test-fixture-password-2026!"


@pytest.fixture
def auth_app(migrated_db):
    settings, engine = migrated_db
    config = settings.model_copy(
        update={
            "auth_seed_admin_email": ADMIN_EMAIL,
            "auth_seed_admin_password": SecretStr(PASSWORD),
            "auth_seed_user_email": USER_EMAIL,
            "auth_seed_user_password": SecretStr(PASSWORD),
            "auth_allowed_origins": ORIGIN + ",http://localhost:4200",
        }
    )
    seed_users(engine, config)
    return create_app(config), engine, config


def login(client, email=USER_EMAIL, password=PASSWORD):
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    csrf = response.json()["data"]["csrf_token"]
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )


def test_password_hash_salted_and_not_plaintext():
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second and PASSWORD not in first
    assert verify_password(PASSWORD, first)
    assert not verify_password("wrong", first)
    assert not verify_password(PASSWORD, "malformed")
    with pytest.raises(ValueError):
        hash_password("short")


def test_login_rotates_session_logout_revokes_and_no_secret_in_profile(auth_app):
    app, engine, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.get("/api/v1/auth/csrf").status_code == 200
        anonymous = client.cookies.get("crypto_sid")
        assert client.get("/api/v1/auth/me").status_code == 401
        response = login(client)
        assert response.status_code == 200
        token = client.cookies.get("crypto_sid")
        assert token != anonymous
        assert "httponly" in response.headers["set-cookie"].lower()
        assert "samesite=lax" in response.headers["set-cookie"].lower()
        me = client.get("/api/v1/auth/me?user_id=999")
        assert me.status_code == 200 and me.json()["data"]["email"] == USER_EMAIL
        assert "password" not in me.text and "token" not in me.text
        assert me.headers["cache-control"] == "no-store"
        with Session(engine) as session:
            record = session.get(AuthSession, token_digest(token))
            assert record is not None and record.token_hash != token
            assert session.get(AuthSession, token_digest(anonymous)).revoked_at is not None
        csrf = response.json()["data"]["csrf_token"]
        assert (
            client.post(
                "/api/v1/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
            ).status_code
            == 200
        )
        client.cookies.set("crypto_sid", token)
        assert client.get("/api/v1/auth/me").status_code == 401


def test_generic_credentials_unknown_inactive_and_wrong_password(auth_app):
    app, engine, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        responses = [
            login(client, email, "wrong-password") for email in (USER_EMAIL, "absent@example.test")
        ]
        with Session(engine) as session, session.begin():
            session.scalar(select(User).where(User.email == USER_EMAIL)).is_active = False
        responses.append(login(client))
        assert all(r.status_code == 401 for r in responses)
        assert len({(r.json()["code"], r.json()["message"]) for r in responses}) == 1
        assert all(PASSWORD not in r.text for r in responses)


def test_logout_revokes_only_the_corresponding_session(auth_app):
    app, _, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as first, TestClient(app, base_url=ORIGIN) as second:
        response = login(first)
        assert response.status_code == login(second).status_code == 200
        assert (
            first.post(
                "/api/v1/auth/logout",
                headers={"Origin": ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]},
            ).status_code
            == 200
        )
        assert first.get("/api/v1/auth/me").status_code == 401
        assert second.get("/api/v1/auth/me").status_code == 200


@pytest.mark.parametrize("field", ["expires_at", "last_seen_at", "revoked_at"])
def test_expired_idle_or_revoked_sessions_cannot_access(auth_app, field):
    app, engine, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200
        token = client.cookies.get("crypto_sid")
        with Session(engine) as session, session.begin():
            setattr(
                session.get(AuthSession, token_digest(token)),
                field,
                datetime.now(UTC) - timedelta(hours=1),
            )
        assert client.get("/api/v1/auth/me").status_code == 401


def test_role_and_active_account_checked_on_every_request(auth_app):
    app, engine, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/admin/session-status").status_code == 401
        assert login(client).status_code == 200
        assert client.get("/api/v1/admin/session-status").status_code == 403
        assert login(client, ADMIN_EMAIL).status_code == 200
        assert client.get("/api/v1/admin/session-status").status_code == 200
        with Session(engine) as session, session.begin():
            session.scalar(select(User).where(User.email == ADMIN_EMAIL)).role = "USER"
        assert client.get("/api/v1/admin/session-status").status_code == 403
        with Session(engine) as session, session.begin():
            session.scalar(select(User).where(User.email == ADMIN_EMAIL)).is_active = False
        assert client.get("/api/v1/auth/me").status_code == 401


def test_csrf_enforced_on_login_logout_and_cors_whitelist(auth_app):
    app, _, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        token = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
        body = {"email": USER_EMAIL, "password": PASSWORD}
        assert (
            client.post("/api/v1/auth/login", json=body, headers={"Origin": ORIGIN}).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/login", json=body, headers={"X-CSRF-Token": token}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                json=body,
                headers={"Origin": "https://evil.example", "X-CSRF-Token": token},
            ).status_code
            == 403
        )
        response = login(client)
        assert response.status_code == 200
        assert (
            client.post(
                "/api/v1/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": token}
            ).status_code
            == 403
        )  # Old pre-login CSRF.
        assert client.get("/api/v1/auth/me").status_code == 200
        for origin, status in (("http://localhost:4200", 200), ("https://evil.example", 400)):
            preflight = client.options(
                "/api/v1/auth/logout",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "X-CSRF-Token",
                },
            )
            assert preflight.status_code == status
            if status == 200:
                assert preflight.headers["access-control-allow-origin"] == origin
            else:
                assert "access-control-allow-origin" not in preflight.headers


def test_rate_limit_shared_across_api_processes_and_forwarded_ip_is_not_trusted(auth_app):
    app, engine, config = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        csrf = client.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
        for attempt in range(6):
            result = client.post(
                "/api/v1/auth/login",
                json={"email": USER_EMAIL, "password": "wrong-password"},
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": csrf,
                    "X-Forwarded-For": f"192.0.2.{attempt}",
                },
            )
        assert result.status_code == 429 and int(result.headers["retry-after"]) > 0
    with TestClient(create_app(config), base_url=ORIGIN) as other:
        assert login(other, password="wrong-password").status_code == 429
    with Session(engine) as session, session.begin():
        for bucket in session.scalars(select(AuthRateBucket)):
            bucket.started_at = datetime.now(UTC) - timedelta(hours=1)
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200


def test_seed_idempotent_does_not_reset_password_or_escalate_role(auth_app):
    _, engine, config = auth_app
    seed_users(engine, config)
    changed = config.model_copy(
        update={"auth_seed_user_password": SecretStr("Different-secret-123!")}
    )
    seed_users(engine, changed)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 2
        assert verify_password(
            PASSWORD, session.scalar(select(User.password_hash).where(User.email == USER_EMAIL))
        )
    with Session(engine) as session, session.begin():
        session.scalar(select(User).where(User.email == ADMIN_EMAIL)).role = "USER"
    with pytest.raises(ValueError, match="SEED_ROLE_CONFLICT"):
        seed_users(engine, config)


@pytest.mark.parametrize("other_role", ["USER", "ADMIN"])
def test_private_resource_pattern_checks_storage_owner_even_for_admin(auth_app, other_role):
    app, engine, _ = auth_app
    with Session(engine) as session, session.begin():
        owner_id = session.scalar(select(User.id).where(User.email == USER_EMAIL))
        session.scalar(select(User).where(User.email == ADMIN_EMAIL)).role = other_role
    # Test-only fixture endpoint: no pretend watchlist/chat table in the product.
    resources = {1: {"user_id": owner_id, "content": "private fixture"}}

    @app.api_route("/test/private/{resource_id}", methods=["GET", "PATCH"])
    def private(resource_id: int, request: Request):
        principal = app.state.auth.current_user(request)
        resource = resources.get(resource_id)
        if resource is None:
            raise AuthError(404, "NOT_FOUND", "Resource not found.")
        require_owner(resource["user_id"], principal)
        return {"content": resource["content"]}

    with TestClient(app, base_url=ORIGIN) as owner, TestClient(app, base_url=ORIGIN) as other:
        assert login(owner).status_code == 200
        response = login(other, ADMIN_EMAIL)
        assert response.status_code == 200
        assert owner.get("/test/private/1").status_code == 200
        for path in ("/test/private/1", "/test/private/999"):
            denied = other.get(path, params={"user_id": owner_id})
            assert denied.status_code == 404 and "private fixture" not in denied.text
        assert (
            other.patch(
                "/test/private/1",
                json={"user_id": owner_id},
                headers={"Origin": ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]},
            ).status_code
            == 404
        )


def test_secure_cookies_and_deployment_configuration(auth_app):
    _, _, config = auth_app
    secure = config.model_copy(
        update={"auth_cookie_secure": True, "auth_allowed_origins": "https://example.test"}
    )
    with TestClient(create_app(secure), base_url="https://example.test") as client:
        response = client.get("/api/v1/auth/csrf")
        cookie = response.headers["set-cookie"].lower()
        assert "__host-crypto_sid=" in cookie and "secure" in cookie and "httponly" in cookie
        assert "domain=" not in cookie
    for kwargs in ({"auth_allowed_origins": "*"}, {"app_env": "production"}):
        with pytest.raises(ValidationError):
            Settings(**kwargs)


def test_atomic_rate_limit_under_concurrency(auth_app):
    app, _, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as bootstrap:
        csrf = bootstrap.get("/api/v1/auth/csrf").json()["data"]["csrf_token"]
        cookie = bootstrap.cookies.get("crypto_sid")

    def attempt(_):
        with TestClient(app, base_url=ORIGIN) as client:
            client.cookies.set("crypto_sid", cookie)
            return client.post(
                "/api/v1/auth/login",
                json={"email": "absent@example.test", "password": "wrong-password"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            ).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(attempt, range(6)))
    assert statuses.count(401) == 5 and statuses.count(429) == 1
