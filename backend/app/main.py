from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import AppMetadata, WorkerHeartbeat, make_engine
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

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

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
            market = source_health(session, config)
        worker_ready = (
            heartbeat is not None and 0 <= (database_now - heartbeat).total_seconds() <= 30
        )
        return {
            "api": "ready",
            "database": "ready",
            "worker": "ready" if worker_ready else "waiting",
            "worker_last_seen_at": heartbeat.isoformat() if heartbeat else None,
            "market_data": (
                "continuous" if market["quality_status"] == "FRESH" else "historical_only"
            )
            if has_history
            else "not_initialized",
            "market": market,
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
