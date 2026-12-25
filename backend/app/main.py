from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth.routes import auth_router
from app.auth.service import AuthBackend, AuthError
from app.backtests.evaluation_routes import evaluation_router
from app.backtests.routes import backtest_router
from app.config import Settings
from app.database import AppMetadata, WorkerHeartbeat, make_engine
from app.decisions.routes import decision_router
from app.knowledge.routes import knowledge_router
from app.management.routes import management_router
from app.management.statistics import statistics_router
from app.market.contexts import CONTEXTS
from app.market.health import source_health
from app.market.models import Candle
from app.market.routes import market_router


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    engine = make_engine(config)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        engine.dispose()

    app = FastAPI(title="Crypto Analysis API", version="0.1.0", lifespan=lifespan)
    auth = AuthBackend(engine, config)
    app.state.auth = auth
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith(("/api/v1/auth/", "/api/v1/admin/")) or getattr(
            request.state, "authenticated", False
        ):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(AuthError)
    async def auth_error(request: Request, error):
        return JSONResponse(
            status_code=error.status,
            content={
                "code": error.code,
                "message": error.message,
                "request_id": request.state.request_id,
            },
            headers=error.headers,
        )

    def status_payload():
        with Session(engine) as session:
            session.execute(text("SELECT 1"))
            seeded = session.get(AppMetadata, "scaffold_version") is not None
            if not seeded:
                raise RuntimeError("Seed required")
            heartbeat = session.scalar(
                select(WorkerHeartbeat.last_seen_at).where(
                    WorkerHeartbeat.service == "market-worker"
                )
            )
            database_now = session.scalar(select(func.clock_timestamp()))
            has_history = session.scalar(select(Candle.id).limit(1)) is not None
            contexts = [
                dict(
                    symbol=symbol,
                    interval=interval,
                    **source_health(session, config, symbol=symbol, interval=interval),
                )
                for symbol, interval in CONTEXTS
            ]
            market = next(
                row for row in contexts if row["symbol"] == "BTCUSDT" and row["interval"] == "15m"
            )
        worker_ready = (
            heartbeat is not None and 0 <= (database_now - heartbeat).total_seconds() <= 30
        )
        return {
            "api": "ready",
            "database": "ready",
            "worker": "ready" if worker_ready else "waiting",
            "worker_last_seen_at": heartbeat.isoformat() if heartbeat else None,
            "market_data": (
                "continuous"
                if all(row["quality_status"] == "FRESH" for row in contexts)
                else "historical_only"
            )
            if has_history
            else "not_initialized",
            "market": market,
            "contexts": contexts,
        }

    def unavailable(request: Request):
        return JSONResponse(
            status_code=503,
            content={
                "code": "DEPENDENCY_UNAVAILABLE",
                "message": "Database is unavailable or not initialized.",
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, error):
        return unavailable(request)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error):
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "Invalid request parameters.",
                "request_id": request.state.request_id,
            },
        )

    app.include_router(market_router(engine, config))
    app.include_router(auth_router(auth))
    app.include_router(decision_router(engine, config, auth))
    app.include_router(backtest_router(engine, config, auth))
    app.include_router(evaluation_router(engine, auth))
    app.include_router(management_router(engine, config, auth))
    app.include_router(statistics_router(engine, auth))
    app.include_router(knowledge_router(auth))

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(request: Request):
        try:
            status_payload()
            return {"status": "ready"}
        except (SQLAlchemyError, RuntimeError):
            return unavailable(request)

    @app.get("/api/v1/system/status")
    def system_status(request: Request):
        try:
            return {
                "data": status_payload(),
                "meta": {"as_of": datetime.now(UTC).isoformat()},
                "request_id": request.state.request_id,
            }
        except (SQLAlchemyError, RuntimeError):
            return unavailable(request)

    return app


def application():
    """Uvicorn factory avoids loading local secrets merely on module import."""
    return create_app()
