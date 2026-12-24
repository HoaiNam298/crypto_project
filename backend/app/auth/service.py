import hmac
import math
import secrets
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Request
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth.models import AuthRateBucket, AuthSession, User
from app.auth.security import hash_password, token_digest


class AuthError(Exception):
    def __init__(self, status, code, message, *, headers=None):
        self.status, self.code, self.message = status, code, message
        self.headers = headers or {}


@dataclass(frozen=True)
class Principal:
    id: int
    email: str
    role: str


def require_owner(owner_id, principal):
    """Call with the owner read from storage, never an owner supplied by the client."""
    if owner_id != principal.id:
        raise AuthError(404, "NOT_FOUND", "Resource not found.")


def seed_users(engine, settings):
    accounts = [
        (
            settings.auth_seed_admin_email.strip().lower(),
            settings.auth_seed_admin_password.get_secret_value(),
            "ADMIN",
        ),
        (
            settings.auth_seed_user_email.strip().lower(),
            settings.auth_seed_user_password.get_secret_value(),
            "USER",
        ),
    ]
    if accounts[0][0] == accounts[1][0]:
        raise ValueError("SEED_EMAILS_MUST_DIFFER")
    # Serialize two init processes without silently replacing passwords or granting roles.
    with Session(engine) as session, session.begin():
        from sqlalchemy import text

        session.execute(text("SELECT pg_advisory_xact_lock(60615002)"))
        for email, password, role in accounts:
            if not password:
                continue
            if not email or len(email) > 254 or "@" not in email:
                raise ValueError("INVALID_SEED_EMAIL")
            existing = session.scalar(select(User).where(User.email == email))
            if existing:
                if existing.role != role:
                    raise ValueError("SEED_ROLE_CONFLICT")
                continue
            session.add(User(email=email, password_hash=hash_password(password), role=role))


class AuthBackend:
    def __init__(self, engine, settings):
        self.engine, self.settings = engine, settings
        self.cookie_name = "__Host-crypto_sid" if settings.auth_cookie_secure else "crypto_sid"

    def origin(self, request):
        if request.headers.get("origin") not in self.settings.allowed_origins:
            raise AuthError(403, "CSRF_REJECTED", "Request could not be verified.")

    def limits(self, request, email=None):
        # Do not trust forwarded IP headers supplied by clients. Behind Nginx this
        # peer bucket is shared; the separate account bucket still isolates attempts.
        peer = request.client.host if request.client else "unknown"
        limits = (
            [(f"csrf:{peer}", 60, 60)]
            if email is None
            else [
                (f"login-peer:{peer}", 30, 60),
                (f"login-account:{email}", 5, 900),
            ]
        )
        blocked = []
        with Session(self.engine) as session, session.begin():
            now = session.scalar(select(func.clock_timestamp()))
            for name, maximum, window in sorted(limits, key=lambda x: token_digest(x[0])):
                expired = AuthRateBucket.started_at <= now - timedelta(seconds=window)
                statement = insert(AuthRateBucket).values(
                    key_hash=token_digest(name), started_at=now, attempts=1
                )
                row = session.execute(
                    statement.on_conflict_do_update(
                        index_elements=["key_hash"],
                        set_={
                            "started_at": case((expired, now), else_=AuthRateBucket.started_at),
                            "attempts": case((expired, 1), else_=AuthRateBucket.attempts + 1),
                        },
                    ).returning(AuthRateBucket.started_at, AuthRateBucket.attempts)
                ).one()
                if row.attempts > maximum:
                    blocked.append(
                        max(
                            1,
                            math.ceil(
                                (row.started_at + timedelta(seconds=window) - now).total_seconds()
                            ),
                        )
                    )
        if blocked:
            raise AuthError(
                429,
                "RATE_LIMITED",
                "Too many attempts. Try again later.",
                headers={"Retry-After": str(max(blocked))},
            )

    def load(self, session, request, *, required=True):
        token = request.cookies.get(self.cookie_name, "")
        record = None
        if len(token) == 43 and token.isascii():
            record = session.scalar(
                select(AuthSession)
                .where(AuthSession.token_hash == token_digest(token))
                .with_for_update()
            )
        now = session.scalar(select(func.clock_timestamp()))
        if record and (
            record.revoked_at is not None
            or record.expires_at <= now
            or record.last_seen_at <= now - timedelta(minutes=self.settings.auth_idle_minutes)
        ):
            record = None
        user = session.get(User, record.user_id) if record and record.user_id else None
        if user is not None and not user.is_active:
            record, user = None, None
        if required and (record is None or user is None):
            raise AuthError(401, "UNAUTHENTICATED", "Please sign in.")
        return record, user, now

    def csrf(self, request, record):
        self.origin(request)
        supplied = request.headers.get("x-csrf-token", "")
        if (
            record is None
            or len(supplied) != 43
            or not supplied.isascii()
            or not hmac.compare_digest(record.csrf_token, supplied)
        ):
            raise AuthError(403, "CSRF_REJECTED", "Request could not be verified.")

    def set_cookie(self, response, token, seconds):
        response.set_cookie(
            self.cookie_name,
            token,
            max_age=seconds,
            path="/",
            httponly=True,
            secure=self.settings.auth_cookie_secure,
            samesite="lax",
        )

    def new_session(self, session, now, user_id=None):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        seconds = self.settings.auth_session_hours * 3600 if user_id else 600
        record = AuthSession(
            token_hash=token_digest(token),
            user_id=user_id,
            csrf_token=csrf,
            last_seen_at=now,
            expires_at=now + timedelta(seconds=seconds),
        )
        session.add(record)
        return token, record, seconds

    def current_user(self, request: Request):
        with Session(self.engine) as session, session.begin():
            record, user, now = self.load(session, request)
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                self.csrf(request, record)
            record.last_seen_at = now
            request.state.authenticated = True
            return Principal(user.id, user.email, user.role)

    def admin(self, request: Request):
        principal = self.current_user(request)
        if principal.role != "ADMIN":
            raise AuthError(403, "FORBIDDEN", "Access denied.")
        return principal
