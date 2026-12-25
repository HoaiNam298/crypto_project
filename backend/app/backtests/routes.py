from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.service import AuthError, require_owner
from app.backtests.models import BacktestDataset, BacktestRun, BacktestSample
from app.backtests.service import create_run
from app.database import Job


class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{16,80}$")
    symbol: Literal["BTCUSDT", "ETHUSDT"]
    interval: Literal["15m", "1h"]
    split: Literal["development", "validation", "final_test"]
    strategy: Literal["TREND_V1", "BASE_PREV_RETURN_V1"] = "TREND_V1"
    start: datetime | None = None
    end: datetime | None = None
    release_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def backtest_router(engine, settings, auth):
    router = APIRouter(prefix="/api/v1", tags=["backtests"])

    def response(request, data, **meta):
        return dict(data=data, meta=meta, request_id=request.state.request_id)

    def owned(session, run_id, principal, *, lock=False):
        query = (
            select(BacktestRun, Job)
            .join(Job, Job.id == BacktestRun.job_id)
            .where(BacktestRun.id == run_id)
        )
        if lock:
            query = query.with_for_update(of=Job)
        row = session.execute(query).first()
        if row is None:
            raise AuthError(404, "NOT_FOUND", "Resource not found.")
        require_owner(row.BacktestRun.owner_id, principal)
        return row

    def serialize(run, job, *, detail=False):
        data = dict(
            id=str(run.id),
            status=job.status,
            attempts=job.attempts,
            error_code=job.error_code,
            progress=run.progress,
            total=run.config["total"],
            config=run.config,
            created_at=run.created_at.isoformat(),
        )
        if detail:
            data.update(provenance=run.provenance, report=run.report)
        return data

    @router.get("/backtest-datasets")
    def datasets(request: Request):
        auth.current_user(request)
        with Session(engine) as session:
            rows = session.scalars(
                select(BacktestDataset)
                .where(BacktestDataset.ready.is_(True))
                .order_by(BacktestDataset.created_at.desc())
                .limit(20)
            )
            return response(
                request,
                [
                    dict(
                        version=r.version,
                        dataset_id=r.manifest["config"]["dataset_id"],
                        symbols=r.manifest["config"]["symbols"],
                        intervals=r.manifest["config"]["intervals"],
                        splits=r.manifest["config"]["splits"],
                        final_test_locked=True,
                    )
                    for r in rows
                ],
            )

    @router.post("/backtests", status_code=202)
    def create(request: Request, body: BacktestRequest):
        user = auth.current_user(request)
        run_id = create_run(engine, settings, user.id, body)
        with Session(engine) as session:
            run, job = owned(session, run_id, user)
            return response(request, serialize(run, job))

    @router.get("/backtests")
    def listing(
        request: Request,
        limit: int = Query(10, ge=1, le=100),
        offset: int = Query(0, ge=0, le=10000),
    ):
        user = auth.current_user(request)
        with Session(engine) as session:
            total = session.scalar(
                select(func.count()).select_from(BacktestRun).where(BacktestRun.owner_id == user.id)
            )
            rows = session.execute(
                select(BacktestRun, Job)
                .join(Job, Job.id == BacktestRun.job_id)
                .where(BacktestRun.owner_id == user.id)
                .order_by(BacktestRun.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            return response(
                request, [serialize(r, j) for r, j in rows], total=total, limit=limit, offset=offset
            )

    @router.get("/backtests/{run_id}")
    def detail(request: Request, run_id: UUID):
        user = auth.current_user(request)
        with Session(engine) as session:
            run, job = owned(session, run_id, user)
            return response(request, serialize(run, job, detail=True))

    @router.get("/backtests/{run_id}/samples")
    def samples(
        request: Request,
        run_id: UUID,
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
    ):
        user = auth.current_user(request)
        with Session(engine) as session:
            run, _ = owned(session, run_id, user)
            data = list(
                session.scalars(
                    select(BacktestSample.payload)
                    .where(BacktestSample.run_id == run.id)
                    .order_by(BacktestSample.as_of)
                    .offset(offset)
                    .limit(limit)
                )
            )
            return response(request, data, total=run.progress, limit=limit, offset=offset)

    @router.post("/backtests/{run_id}/cancel")
    def cancel(request: Request, run_id: UUID):
        user = auth.current_user(request)
        with Session(engine) as session, session.begin():
            run, job = owned(session, run_id, user, lock=True)
            if job.status in {"QUEUED", "RUNNING"}:
                job.status = "CANCELED"
                job.lease_until = job.lease_token = job.claimed_by = None
                job.updated_at = session.scalar(select(func.clock_timestamp()))
            return response(request, serialize(run, job))

    return router
