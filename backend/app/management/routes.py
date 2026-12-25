from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth.service import AuthError, require_owner
from app.backtests.models import BacktestRun
from app.backtests.service import runner_version
from app.database import Job
from app.decisions.models import ActiveStrategy, AnalysisVersion
from app.decisions.versions import digest, manifests
from app.management.models import AuditLog, StrategyRevision, VersionActivation, WatchlistItem
from app.management.versions import template_key
from app.market.contexts import SYMBOLS
from app.market.health import source_health
from app.market.models import Candle, MarketSymbol


def audit(session, actor, action, entity, before=None, after=None):
    session.add(AuditLog(actor_id=actor, action=action, entity=entity, before=before, after=after))


class SymbolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(pattern=r"^[A-Z0-9_]{1,64}$")


class EnableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class RevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[A-Z][A-Z0-9_]{3,79}$")
    template: Literal["TREND_V1", "BASE_PREV_RETURN_V1"]


class SyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interval: Literal["15m", "1h"]
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9_-]{16,80}$")


class ActivationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


def management_router(engine, settings, auth):
    router = APIRouter(prefix="/api/v1", tags=["workspace"])

    def reply(request, data, **meta):
        return dict(data=data, meta=meta, request_id=request.state.request_id)

    def symbol_record(session, symbol, lock=False):
        query = select(MarketSymbol).where(
            MarketSymbol.symbol == symbol,
            MarketSymbol.exchange == "BINANCE",
            MarketSymbol.market == "USD_M_FUTURES",
        )
        row = session.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise AuthError(404, "NOT_FOUND", "Symbol not found.")
        return row

    def symbol_data(row):
        return dict(
            symbol=row.symbol,
            eligible=row.eligible,
            analysis_enabled=row.supported,
            supported=row.symbol in SYMBOLS,
            status=row.status,
            market=row.market,
        )

    @router.get("/symbols")
    def search(
        request: Request, q: str = Query("", max_length=64), limit: int = Query(20, ge=1, le=50)
    ):
        auth.current_user(request)
        with Session(engine) as session:
            rows = session.scalars(
                select(MarketSymbol)
                .where(
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                    MarketSymbol.eligible.is_(True),
                    MarketSymbol.symbol.startswith(q.upper(), autoescape=True),
                )
                .order_by(MarketSymbol.symbol)
                .limit(limit)
            )
            return reply(request, [symbol_data(row) for row in rows])

    @router.get("/watchlist")
    def watchlist(request: Request):
        user = auth.current_user(request)
        with Session(engine) as session:
            rows = session.execute(
                select(WatchlistItem, MarketSymbol)
                .join(MarketSymbol)
                .where(WatchlistItem.owner_id == user.id)
                .order_by(WatchlistItem.created_at, WatchlistItem.id)
            )
            return reply(
                request,
                [
                    dict(id=item.id, created_at=item.created_at.isoformat(), **symbol_data(symbol))
                    for item, symbol in rows
                ],
            )

    @router.post("/watchlist", status_code=201)
    def add_watchlist(request: Request, body: SymbolRequest):
        user = auth.current_user(request)
        with Session(engine) as session, session.begin():
            session.execute(
                text("SELECT pg_advisory_xact_lock(60617001,:owner)"), dict(owner=user.id)
            )
            symbol = symbol_record(session, body.symbol)
            if not symbol.eligible or symbol.status != "TRADING":
                raise AuthError(
                    422, "SYMBOL_INACTIVE", "Only currently eligible symbols can be added."
                )
            existing = session.scalar(
                select(WatchlistItem).where(
                    WatchlistItem.owner_id == user.id, WatchlistItem.symbol_id == symbol.id
                )
            )
            if existing is None:
                count = session.scalar(
                    select(func.count())
                    .select_from(WatchlistItem)
                    .where(WatchlistItem.owner_id == user.id)
                )
                if count >= 100:
                    raise AuthError(429, "WATCHLIST_LIMIT", "Watchlist limit reached.")
                existing = WatchlistItem(owner_id=user.id, symbol_id=symbol.id)
                session.add(existing)
                session.flush()
            return reply(request, dict(id=existing.id, **symbol_data(symbol)))

    @router.delete("/watchlist/{item_id}")
    def delete_watchlist(request: Request, item_id: int):
        user = auth.current_user(request)
        with Session(engine) as session, session.begin():
            item = session.get(WatchlistItem, item_id)
            if item is None:
                raise AuthError(404, "NOT_FOUND", "Watchlist item not found.")
            require_owner(item.owner_id, user)
            session.delete(item)
            return reply(request, dict(deleted=True))

    @router.get("/strategy-versions")
    def public_versions(request: Request):
        auth.current_user(request)
        with Session(engine) as session:
            pointers = dict(
                session.execute(select(ActiveStrategy.name, ActiveStrategy.version_key)).all()
            )
            rows = session.scalars(
                select(AnalysisVersion)
                .where(AnalysisVersion.kind == "STRATEGY")
                .order_by(AnalysisVersion.created_at, AnalysisVersion.key)
            )
            data = []
            for row in rows:
                try:
                    template = template_key(session, row.key)
                except ValueError:
                    continue
                data.append(
                    dict(
                        key=row.key,
                        template=template,
                        digest=row.digest,
                        active=row.key in pointers.values(),
                    )
                )
            return reply(request, data, active=pointers)

    @router.get("/admin/symbols")
    def admin_symbols(request: Request):
        auth.admin(request)
        with Session(engine) as session:
            data = []
            for symbol in session.scalars(
                select(MarketSymbol)
                .where(
                    MarketSymbol.symbol.in_(SYMBOLS),
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                )
                .order_by(MarketSymbol.symbol)
            ):
                contexts = []
                for interval in ("15m", "1h"):
                    count = session.scalar(
                        select(func.count())
                        .select_from(Candle)
                        .where(Candle.symbol_id == symbol.id, Candle.interval == interval)
                    )
                    health = source_health(
                        session, settings, symbol=symbol.symbol, interval=interval
                    )
                    contexts.append(dict(interval=interval, candles=count, **health))
                state = (
                    "HALTED"
                    if not symbol.eligible
                    else "OFF"
                    if not symbol.supported
                    else "INITIALIZING"
                    if any(c["candles"] < 250 for c in contexts)
                    else "DEGRADED"
                    if any(c["quality_status"] != "FRESH" for c in contexts)
                    else "READY"
                )
                data.append(
                    dict(**symbol_data(symbol), initialization_status=state, contexts=contexts)
                )
            return reply(request, data)

    @router.put("/admin/symbols/{symbol}/analysis")
    def enable(request: Request, symbol: str, body: EnableRequest):
        user = auth.admin(request)
        if symbol not in SYMBOLS:
            raise AuthError(422, "UNSUPPORTED_CONTEXT", "Only BTC/ETH analysis is supported.")
        with Session(engine) as session, session.begin():
            row = symbol_record(session, symbol, lock=True)
            if body.enabled and not row.eligible:
                raise AuthError(409, "SYMBOL_INACTIVE", "Symbol is not eligible.")
            if row.supported != body.enabled:
                before = dict(enabled=row.supported)
                row.supported = body.enabled
                audit(
                    session, user.id, "symbol.analysis", symbol, before, dict(enabled=body.enabled)
                )
            return reply(request, symbol_data(row))

    @router.post("/admin/symbols/{symbol}/sync", status_code=202)
    def synchronize(request: Request, symbol: str, body: SyncRequest):
        user = auth.admin(request)
        if symbol not in SYMBOLS:
            raise AuthError(422, "UNSUPPORTED_CONTEXT", "Only BTC/ETH contexts are supported.")
        with Session(engine) as session, session.begin():
            session.execute(text("SELECT pg_advisory_xact_lock(60617002)"))
            row = symbol_record(session, symbol)
            if not row.supported or not row.eligible:
                raise AuthError(409, "ANALYSIS_DISABLED", "Enable the supported symbol first.")
            key = f"sync:{body.idempotency_key}"
            job = session.scalar(select(Job).where(Job.job_key == key))
            if job and (
                job.payload.get("symbol") != symbol or job.payload.get("interval") != body.interval
            ):
                raise AuthError(409, "IDEMPOTENCY_CONFLICT", "Key belongs to another context.")
            if job is None:
                job = session.scalar(
                    select(Job).where(
                        Job.kind == "SYNC_CONTEXT",
                        Job.status.in_(["QUEUED", "RUNNING"]),
                        Job.payload["symbol"].astext == symbol,
                        Job.payload["interval"].astext == body.interval,
                    )
                )
            if job is None:
                job = Job(
                    job_key=key,
                    kind="SYNC_CONTEXT",
                    status="QUEUED",
                    attempts=0,
                    payload=dict(symbol=symbol, interval=body.interval),
                )
                session.add(job)
                session.flush()
                audit(
                    session,
                    user.id,
                    "symbol.sync",
                    str(job.id),
                    after=dict(symbol=symbol, interval=body.interval),
                )
            return reply(request, dict(id=job.id, status=job.status))

    @router.get("/admin/versions")
    def versions(request: Request):
        auth.admin(request)
        with Session(engine) as session:
            rows = list(
                session.scalars(
                    select(AnalysisVersion).order_by(
                        AnalysisVersion.created_at, AnalysisVersion.key
                    )
                )
            )
            pointers = dict(
                session.execute(select(ActiveStrategy.name, ActiveStrategy.version_key)).all()
            )
            data = []
            for r in rows:
                try:
                    template = template_key(session, r.key) if r.kind == "STRATEGY" else None
                except ValueError:
                    template = None
                data.append(
                    dict(
                        key=r.key,
                        kind=r.kind,
                        manifest=r.manifest,
                        digest=r.digest,
                        template=template,
                        active=r.key in pointers.values(),
                        created_at=r.created_at.isoformat(),
                    )
                )
            return reply(request, data, active=pointers)

    @router.post("/admin/versions", status_code=201)
    def clone_revision(request: Request, body: RevisionRequest):
        user = auth.admin(request)
        with Session(engine) as session, session.begin():
            session.execute(text("SELECT pg_advisory_xact_lock(60617003)"))
            existing = session.get(AnalysisVersion, body.key)
            if existing:
                rev = session.get(StrategyRevision, body.key)
                if rev is None or rev.template_key != body.template:
                    raise AuthError(409, "VERSION_EXISTS", "Immutable version already exists.")
            else:
                manifest = manifests()[body.template][1]
                session.add(
                    AnalysisVersion(
                        key=body.key, kind="STRATEGY", manifest=manifest, digest=digest(manifest)
                    )
                )
                session.flush()
                session.add(StrategyRevision(version_key=body.key, template_key=body.template))
                audit(
                    session,
                    user.id,
                    "version.create",
                    body.key,
                    after=dict(
                        template=body.template, digest=digest(manifest), formula_changed=False
                    ),
                )
            return reply(request, dict(key=body.key, template=body.template, formula_changed=False))

    @router.post("/admin/versions/{key}/activate")
    def activate(request: Request, key: str, body: ActivationRequest | None = None):
        user = auth.admin(request)
        with Session(engine) as session, session.begin():
            try:
                template = template_key(session, key)
            except ValueError:
                raise AuthError(
                    422,
                    "VERSION_UNSUPPORTED",
                    "Register a supported immutable formula revision first.",
                ) from None
            slot = "TREND" if template == "TREND_V1" else "BASELINE"
            pointer = session.scalar(
                select(ActiveStrategy).where(ActiveStrategy.name == slot).with_for_update()
            )
            if pointer is None:
                raise AuthError(
                    409, "VERSION_NOT_INITIALIZED", "Seed the approved strategy definitions first."
                )
            now = session.scalar(select(func.clock_timestamp()))
            previous = pointer.version_key
            if previous != key:
                session.add(
                    VersionActivation(
                        slot=slot,
                        previous_key=previous,
                        version_key=key,
                        actor_id=user.id,
                        effective_from=now,
                    )
                )
                pointer.version_key = key
                audit(
                    session,
                    user.id,
                    "version.activate",
                    slot,
                    dict(key=previous),
                    dict(key=key, effective_from=now.isoformat()),
                )
            return reply(
                request,
                dict(
                    slot=slot,
                    version_key=key,
                    effective_from=now.isoformat(),
                    changed=previous != key,
                ),
            )

    @router.get("/admin/jobs")
    def jobs(
        request: Request,
        status: Literal["QUEUED", "RUNNING", "SUCCESS", "FAILED", "CANCELED"] | None = None,
        kind: Literal["ANALYZE_CANDLE", "SYNC_CONTEXT", "BACKTEST"] | None = None,
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
    ):
        user = auth.admin(request)
        with Session(engine) as session:
            filters = []
            if status:
                filters.append(Job.status == status)
            if kind:
                filters.append(Job.kind == kind)
            total = session.scalar(select(func.count()).select_from(Job).where(*filters))
            rows = list(
                session.scalars(
                    select(Job).where(*filters).order_by(Job.id.desc()).offset(offset).limit(limit)
                )
            )
            owned = {
                r.job_id
                for r in session.scalars(
                    select(BacktestRun).where(
                        BacktestRun.owner_id == user.id,
                        BacktestRun.job_id.in_([j.id for j in rows]),
                    )
                )
                if r.provenance["runner"] == runner_version()
            }
            return reply(
                request,
                [
                    dict(
                        id=j.id,
                        kind=j.kind,
                        status=j.status,
                        attempts=j.attempts,
                        retry_limit=j.retry_limit,
                        can_retry=j.status == "FAILED"
                        and j.retry_limit < 12
                        and (j.kind != "BACKTEST" or j.id in owned),
                        error_code=j.error_code,
                        created_at=j.created_at.isoformat(),
                        updated_at=j.updated_at.isoformat(),
                        context={
                            k: j.payload.get(k)
                            for k in ("symbol", "symbol_id", "interval")
                            if k in j.payload
                        }
                        if j.kind != "BACKTEST"
                        else None,
                    )
                    for j in rows
                ],
                total=total,
                limit=limit,
                offset=offset,
            )

    @router.post("/admin/jobs/{job_id}/retry")
    def retry(request: Request, job_id: int):
        user = auth.admin(request)
        with Session(engine) as session, session.begin():
            job = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
            if job is None:
                raise AuthError(404, "NOT_FOUND", "Job not found.")
            if job.kind == "BACKTEST":
                run = session.scalar(select(BacktestRun).where(BacktestRun.job_id == job.id))
                if run is None:
                    raise AuthError(404, "NOT_FOUND", "Job not found.")
                require_owner(run.owner_id, user)
                if run.provenance["runner"] != runner_version():
                    raise AuthError(
                        409,
                        "VERSION_CHANGED",
                        "Recreate the run under the current version or restore its frozen code.",
                    )
            if job.status != "FAILED" or job.retry_limit >= 12:
                raise AuthError(
                    409,
                    "RETRY_NOT_ALLOWED",
                    "Only failed jobs with remaining manual retry budget can be retried.",
                )
            before = dict(
                status=job.status,
                attempts=job.attempts,
                retry_limit=job.retry_limit,
                error_code=job.error_code,
            )
            job.status = "QUEUED"
            job.retry_limit = min(12, max(job.retry_limit + 3, job.attempts + 3))
            job.lease_token = job.lease_until = job.claimed_by = None
            job.available_at = job.updated_at = session.scalar(select(func.clock_timestamp()))
            audit(
                session,
                user.id,
                "job.retry",
                str(job.id),
                before,
                dict(status=job.status, attempts=job.attempts, retry_limit=job.retry_limit),
            )
            return reply(
                request,
                dict(
                    id=job.id, status=job.status, attempts=job.attempts, retry_limit=job.retry_limit
                ),
            )

    @router.get("/admin/audit")
    def audits(
        request: Request,
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
    ):
        auth.admin(request)
        with Session(engine) as session:
            total = session.scalar(select(func.count()).select_from(AuditLog))
            rows = session.scalars(
                select(AuditLog).order_by(AuditLog.id.desc()).offset(offset).limit(limit)
            )
            return reply(
                request,
                [
                    dict(
                        id=r.id,
                        actor_id=r.actor_id,
                        action=r.action,
                        entity=r.entity,
                        before=r.before,
                        after=r.after,
                        created_at=r.created_at.isoformat(),
                    )
                    for r in rows
                ],
                total=total,
                limit=limit,
                offset=offset,
            )

    return router
