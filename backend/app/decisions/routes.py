from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.auth.service import AuthError
from app.decisions.models import AnalysisSnapshot, SignalDecision, SignalEvaluation
from app.management.versions import template_key
from app.market.contexts import INTERVAL_MS, SYMBOLS
from app.market.health import source_health
from app.market.models import Candle, CandleCorrection, MarketSymbol

Strategy = str
Mode = Literal["LIVE", "REPLAY"]


def resolve_strategy(session, strategy):
    if strategy in {"TREND_V1", "BASE_PREV_RETURN_V1"}:
        return strategy
    try:
        return template_key(session, strategy)
    except (ValueError, KeyError):
        raise AuthError(
            422, "UNSUPPORTED_STRATEGY", "Supported strategy version required."
        ) from None


def check_context(symbol, interval):
    if symbol not in SYMBOLS or interval not in INTERVAL_MS:
        raise AuthError(422, "UNSUPPORTED_CONTEXT", "Supported analysis: BTCUSDT/ETHUSDT, 15m/1h.")


def decision_data(decision, evaluation, reference_price):
    return dict(
        id=decision.id,
        snapshot_id=decision.snapshot_id,
        strategy_version=decision.strategy_version,
        evaluation_version=decision.evaluation_version,
        execution_mode=decision.execution_mode,
        direction=decision.direction,
        reference_open_time=decision.reference_open_time.isoformat(),
        reference_price=reference_price,
        market_as_of=decision.market_as_of.isoformat(),
        received_at=decision.received_at.isoformat(),
        generated_at=decision.generated_at.isoformat(),
        target_at=decision.target_at.isoformat(),
        late=decision.late,
        effective=decision.effective,
        eligible=decision.eligible,
        quality_status=decision.quality_status,
        evaluation_status=decision.evaluation_status,
        evaluation_reason=decision.evaluation_reason,
        evidence_status=decision.evidence_status,
        reasons=decision.reason_snapshot,
        timing=decision.timing,
        evaluation=dict(
            status=evaluation.status,
            actual=evaluation.actual,
            correct=evaluation.correct,
            return_value=evaluation.return_value,
            reason_code=evaluation.reason_code,
            evaluated_at=evaluation.evaluated_at.isoformat(),
            target_candle_id=evaluation.target_candle_id,
        )
        if evaluation
        else None,
    )


def decision_router(engine, settings, auth):
    router = APIRouter(prefix="/api/v1", tags=["analysis"])

    def base_query(symbol, interval, strategy, execution_mode):
        return (
            select(
                SignalDecision,
                SignalEvaluation,
                AnalysisSnapshot.result["primary"]["reference_price"].astext.label(
                    "reference_price"
                ),
            )
            .join(Candle, Candle.id == SignalDecision.reference_id)
            .join(MarketSymbol, MarketSymbol.id == Candle.symbol_id)
            .join(AnalysisSnapshot, AnalysisSnapshot.id == SignalDecision.snapshot_id)
            .outerjoin(
                SignalEvaluation,
                and_(
                    SignalEvaluation.decision_id == SignalDecision.id,
                    SignalEvaluation.evaluation_version == SignalDecision.evaluation_version,
                ),
            )
            .where(
                MarketSymbol.symbol == symbol,
                MarketSymbol.exchange == "BINANCE",
                MarketSymbol.market == "USD_M_FUTURES",
                Candle.interval == interval,
                SignalDecision.strategy_version == strategy,
                SignalDecision.execution_mode == execution_mode,
                SignalDecision.run_scope == "DEFAULT",
            )
        )

    @router.get("/symbols/{symbol}/analysis")
    def analysis(
        request: Request,
        symbol: str,
        interval: str = "15m",
        strategy: Strategy = "TREND_V1",
        execution_mode: Mode = "LIVE",
        decision_id: int | None = Query(None, ge=1),
    ):
        auth.current_user(request)
        check_context(symbol, interval)
        with Session(engine) as session:
            from app.backtests.releases import context_evidence

            template = resolve_strategy(session, strategy)

            source = source_health(session, settings, symbol=symbol, interval=interval)
            query = base_query(symbol, interval, strategy, execution_mode)
            if decision_id is not None:
                query = query.where(SignalDecision.id == decision_id)
            row = session.execute(
                query.order_by(SignalDecision.market_as_of.desc(), SignalDecision.id.desc()).limit(
                    1
                )
            ).first()
            latest_closed = session.scalar(
                select(func.max(Candle.end_time))
                .join(MarketSymbol)
                .where(
                    MarketSymbol.symbol == symbol,
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                    Candle.interval == interval,
                )
            )
            meta = dict(
                symbol=symbol,
                interval=interval,
                strategy=strategy,
                execution_mode=execution_mode,
                as_of=row[0].market_as_of.isoformat() if row else None,
                quality_status=source["quality_status"],
                source=source,
                latest_closed_end=latest_closed.isoformat() if latest_closed else None,
                snapshot_is_latest=bool(row and row[0].market_as_of == latest_closed),
                evidence=context_evidence(session, symbol, interval, template),
            )
            if row is None:
                if decision_id is not None:
                    raise AuthError(404, "NOT_FOUND", "Decision not found in this context.")
                return dict(data=None, meta=meta, request_id=request.state.request_id)
            snapshot = session.get(AnalysisSnapshot, row[0].snapshot_id)
            ids = [
                item["candle_id"]
                for key in ("primary", "hourly")
                for item in snapshot.inputs.get(key, [])
            ]
            corrections = list(
                session.scalars(
                    select(CandleCorrection).where(
                        CandleCorrection.candle_id.in_(ids),
                        CandleCorrection.status == "PENDING_REVIEW",
                    )
                )
            )
            # Compact, persisted indicator values only. No formula is recomputed for the UI.
            reference = session.get(Candle, row[0].reference_id)
            points = session.execute(
                select(Candle.open_time, AnalysisSnapshot.result["primary"])
                .join(AnalysisSnapshot, AnalysisSnapshot.reference_id == Candle.id)
                .join(SignalDecision, SignalDecision.snapshot_id == AnalysisSnapshot.id)
                .where(
                    Candle.symbol_id == reference.symbol_id,
                    Candle.interval == interval,
                    SignalDecision.strategy_version == strategy,
                    SignalDecision.execution_mode == execution_mode,
                    SignalDecision.run_scope == "DEFAULT",
                    AnalysisSnapshot.algorithm_version == snapshot.algorithm_version,
                    Candle.end_time <= row[0].market_as_of,
                )
                .order_by(Candle.open_time.desc(), AnalysisSnapshot.id.desc())
                .limit(200)
            ).all()
            unique = {}
            for time, result in points:
                unique.setdefault(
                    time.isoformat(), result.get("indicators") if result["eligible"] else None
                )
            series = [
                dict(open_time=time, indicators=values) for time, values in sorted(unique.items())
            ]
            data = dict(
                decision=decision_data(*row),
                snapshot=dict(
                    id=snapshot.id,
                    input_hash=snapshot.input_hash,
                    computed_at=snapshot.computed_at.isoformat(),
                    **snapshot.result["primary"],
                ),
                hourly=snapshot.result.get("hourly"),
                indicator_series=series,
                pending_input_corrections=[
                    dict(id=c.id, candle_id=c.candle_id, detected_at=c.detected_at.isoformat())
                    for c in corrections
                ],
            )
            return dict(data=data, meta=meta, request_id=request.state.request_id)

    @router.get("/signals")
    def history(
        request: Request,
        symbol: str = "BTCUSDT",
        interval: str = "15m",
        strategy: Strategy = "TREND_V1",
        execution_mode: Mode = "LIVE",
        direction: Literal["UP", "DOWN", "ABSTAIN"] | None = None,
        evaluation_status: Literal["PENDING", "EVALUATED", "INVALID"] | None = None,
        from_time: datetime | None = Query(None, alias="from"),
        to_time: datetime | None = Query(None, alias="to"),
        limit: int = Query(10, ge=1, le=100),
        offset: int = Query(0, ge=0, le=10000),
    ):
        auth.current_user(request)
        check_context(symbol, interval)
        if any(t is not None and t.utcoffset() is None for t in (from_time, to_time)):
            raise AuthError(422, "TIMEZONE_REQUIRED", "Use timestamps with UTC offset.")
        if from_time and to_time and from_time >= to_time:
            raise AuthError(422, "INVALID_TIME_RANGE", "from must be before to (exclusive).")
        query = base_query(symbol, interval, strategy, execution_mode)
        if direction:
            query = query.where(SignalDecision.direction == direction)
        if evaluation_status:
            query = query.where(SignalDecision.evaluation_status == evaluation_status)
        if from_time:
            query = query.where(SignalDecision.market_as_of >= from_time)
        if to_time:
            query = query.where(SignalDecision.market_as_of < to_time)
        with Session(engine) as session:
            resolve_strategy(session, strategy)
            total = session.scalar(select(func.count()).select_from(query.subquery()))
            rows = session.execute(
                query.order_by(SignalDecision.market_as_of.desc(), SignalDecision.id.desc())
                .offset(offset)
                .limit(limit)
            ).all()
            return dict(
                data=[decision_data(*row) for row in rows],
                meta=dict(
                    symbol=symbol,
                    interval=interval,
                    strategy=strategy,
                    execution_mode=execution_mode,
                    as_of=rows[0][0].market_as_of.isoformat() if rows else None,
                    limit=limit,
                    offset=offset,
                    total=total,
                ),
                request_id=request.state.request_id,
            )

    return router
