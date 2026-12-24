from dataclasses import asdict
from datetime import timedelta

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import AuthSession, User
from app.auth.security import DUMMY_HASH, verify_password
from app.auth.service import AuthError, Principal


class LoginBody(BaseModel):
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)


def auth_router(auth):
    router = APIRouter(prefix="/api/v1", tags=["auth"])

    @router.get("/auth/csrf")
    def csrf(request: Request, response: Response):
        if request.headers.get("origin"):
            auth.origin(request)
        auth.limits(request)
        with Session(auth.engine) as session, session.begin():
            record, _, now = auth.load(session, request, required=False)
            if record is None:
                token, record, seconds = auth.new_session(session, now)
                auth.set_cookie(response, token, seconds)
            record.last_seen_at = now
            return {
                "data": {"csrf_token": record.csrf_token},
                "request_id": request.state.request_id,
            }

    @router.post("/auth/login")
    def login(
        body: LoginBody,
        request: Request,
        response: Response,
        _csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        email = body.email.strip().lower()
        auth.origin(request)
        auth.limits(request, email)
        invalid = False
        with Session(auth.engine) as session, session.begin():
            previous, _, now = auth.load(session, request, required=False)
            auth.csrf(request, previous)
            user = session.scalar(select(User).where(User.email == email))
            valid = verify_password(
                body.password.get_secret_value(), user.password_hash if user else DUMMY_HASH
            )
            if not valid or user is None or not user.is_active:
                invalid = True
            else:
                previous.revoked_at = now
                token, record, seconds = auth.new_session(session, now, user.id)
                auth.set_cookie(response, token, seconds)
                data = dict(
                    user=asdict(Principal(user.id, user.email, user.role)),
                    csrf_token=record.csrf_token,
                )
        if invalid:
            raise AuthError(401, "INVALID_CREDENTIALS", "Email or password is incorrect.")
        return {"data": data, "request_id": request.state.request_id}

    @router.get("/auth/me")
    def me(request: Request):
        return {"data": asdict(auth.current_user(request)), "request_id": request.state.request_id}

    @router.post("/auth/logout")
    def logout(
        request: Request,
        response: Response,
        _csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ):
        with Session(auth.engine) as session, session.begin():
            record, _, now = auth.load(session, request)
            auth.csrf(request, record)
            record.revoked_at = now
        response.delete_cookie(
            auth.cookie_name,
            path="/",
            httponly=True,
            secure=auth.settings.auth_cookie_secure,
            samesite="lax",
        )
        return {"data": {"logged_out": True}, "request_id": request.state.request_id}

    @router.get("/admin/session-status")
    def session_status(request: Request):
        auth.admin(request)
        with Session(auth.engine) as session:
            now = session.scalar(select(func.clock_timestamp()))
            active = session.scalar(
                select(func.count())
                .select_from(AuthSession)
                .join(User)
                .where(
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > now,
                    AuthSession.last_seen_at
                    > now - timedelta(minutes=auth.settings.auth_idle_minutes),
                    User.is_active.is_(True),
                )
            )
            return {"data": {"active_sessions": active}, "request_id": request.state.request_id}

    return router
