from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.auth.service import AuthError
from app.backtests.metrics import ratio
from app.decisions.models import SignalDecision, SignalEvaluation
from app.decisions.routes import check_context, resolve_strategy
from app.market.models import Candle, MarketSymbol


def statistics_router(engine, auth):
    router = APIRouter(prefix="/api/v1", tags=["statistics"])

    @router.get("/signal-statistics")
    def statistics(
        request: Request,
        symbol: str = "BTCUSDT",
        interval: str = "15m",
        strategy: str = "TREND_V1",
        execution_mode: Literal["LIVE", "REPLAY"] = "LIVE",
        direction: Literal["UP", "DOWN", "ABSTAIN"] | None = None,
        evaluation_status: Literal["PENDING", "EVALUATED", "INVALID"] | None = None,
        start: datetime | None = Query(None, alias="from"),
        end: datetime | None = Query(None, alias="to"),
    ):
        auth.current_user(request)
        check_context(symbol, interval)
        if any(t and t.utcoffset() is None for t in (start, end)) or (
            start and end and start >= end
        ):
            raise AuthError(
                422, "INVALID_TIME_RANGE", "Use ordered timestamps with an explicit timezone."
            )
        query = (
            select(SignalDecision, SignalEvaluation)
            .join(Candle, Candle.id == SignalDecision.reference_id)
            .join(MarketSymbol, MarketSymbol.id == Candle.symbol_id)
        )
        query = query.outerjoin(
            SignalEvaluation,
            and_(
                SignalEvaluation.decision_id == SignalDecision.id,
                SignalEvaluation.evaluation_version == SignalDecision.evaluation_version,
            ),
        ).where(
            MarketSymbol.symbol == symbol,
            MarketSymbol.exchange == "BINANCE",
            MarketSymbol.market == "USD_M_FUTURES",
            Candle.interval == interval,
            SignalDecision.strategy_version == strategy,
            SignalDecision.execution_mode == execution_mode,
            SignalDecision.run_scope == "DEFAULT",
        )
        if direction:
            query = query.where(SignalDecision.direction == direction)
        if evaluation_status:
            query = query.where(SignalDecision.evaluation_status == evaluation_status)
        if start:
            query = query.where(SignalDecision.market_as_of >= start)
        if end:
            query = query.where(SignalDecision.market_as_of < end)
        with Session(engine) as session:
            resolve_strategy(session, strategy)
            total = session.scalar(select(func.count()).select_from(query.subquery()))
            if total > 100000:
                raise AuthError(422, "RANGE_TOO_LARGE", "Narrow the statistics date range.")
            counts = dict(
                total=total, eligible=0, evaluated=0, pending=0, invalid=0, late=0, directed=0
            )
            matrix = {p: {a: 0 for a in ("UP", "DOWN", "FLAT")} for p in ("UP", "DOWN", "ABSTAIN")}
            reasons = {}
            for d, e in session.execute(query.execution_options(yield_per=500)):
                counts["late"] += d.late
                counts["pending"] += d.evaluation_status == "PENDING"
                counts["invalid"] += d.evaluation_status == "INVALID"
                if d.evaluation_reason:
                    reasons[d.evaluation_reason] = reasons.get(d.evaluation_reason, 0) + 1
                eligible = d.eligible and (execution_mode != "LIVE" or not d.late)
                if not eligible:
                    continue
                counts["eligible"] += 1
                counts["directed"] += d.direction != "ABSTAIN"
                if e is not None and e.status == "EVALUATED":
                    counts["evaluated"] += 1
                    matrix[d.direction][e.actual] += 1
            directed = sum(sum(matrix[p].values()) for p in ("UP", "DOWN"))
            wins = matrix["UP"]["UP"] + matrix["DOWN"]["DOWN"]
            data = dict(
                counts=counts,
                coverage=ratio(counts["directed"], counts["eligible"]),
                hit_rate=ratio(wins, directed),
                precision={p: ratio(matrix[p][p], sum(matrix[p].values())) for p in ("UP", "DOWN")},
                recall={
                    p: ratio(matrix[p][p], sum(matrix[d][p] for d in matrix))
                    for p in ("UP", "DOWN")
                },
                confusion=matrix,
                invalid_reasons=reasons,
            )
            return dict(
                data=data,
                meta=dict(
                    symbol=symbol,
                    interval=interval,
                    strategy=strategy,
                    execution_mode=execution_mode,
                    from_time=start.isoformat() if start else None,
                    to_time=end.isoformat() if end else None,
                    late_excluded_from_live_metrics=True,
                ),
                request_id=request.state.request_id,
            )

    return router
