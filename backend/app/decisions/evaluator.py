from datetime import timedelta
from decimal import Decimal

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.decisions.models import (
    AnalysisSnapshot,
    AnalysisVersion,
    SignalDecision,
    SignalEvaluation,
)
from app.decisions.versions import manifests
from app.domain.evaluation import label_outcome
from app.market.contexts import validate_context
from app.market.models import Candle, CandleCorrection, MarketSymbol
from app.market.normalize import CLOCK_SKEW_SECONDS


def evaluate_one(engine, *, symbol=None, interval=None):
    """Durable PENDING scan; symbol lock serializes target/correction writes.

    No wall-clock override in production. BACKTEST uses its own simulation runner (T15).
    Terminal records are append-only; retries and restarts cannot rescore them.
    """
    with Session(engine) as session, session.begin():
        scope = []
        if symbol is not None or interval is not None:
            validate_context(symbol, interval)
            scope = [
                Candle.interval == interval,
                Candle.symbol_id.in_(
                    select(MarketSymbol.id).where(
                        MarketSymbol.symbol == symbol,
                        MarketSymbol.exchange == "BINANCE",
                        MarketSymbol.market == "USD_M_FUTURES",
                    )
                ),
            ]
        now = session.scalar(select(func.clock_timestamp()))
        unevaluated = ~exists(
            select(SignalEvaluation.id).where(
                SignalEvaluation.decision_id == SignalDecision.id,
                SignalEvaluation.evaluation_version == SignalDecision.evaluation_version,
            )
        )
        due = or_(
            (SignalDecision.evaluation_status == "PENDING") & (SignalDecision.target_at <= now),
            SignalDecision.evaluation_status == "INVALID",
        )
        candidate = session.execute(
            select(SignalDecision.id, Candle.symbol_id)
            .join(Candle, Candle.id == SignalDecision.reference_id)
            .where(
                unevaluated,
                due,
                SignalDecision.next_evaluation_at <= now,
                SignalDecision.execution_mode.in_(["LIVE", "REPLAY"]),
                *scope,
            )
            .order_by(SignalDecision.next_evaluation_at, SignalDecision.id)
            .limit(1)
        ).first()
        if candidate is None:
            return False
        session.scalar(
            select(MarketSymbol.id).where(MarketSymbol.id == candidate.symbol_id).with_for_update()
        )
        decision = session.scalar(
            select(SignalDecision)
            .where(SignalDecision.id == candidate.id)
            .with_for_update(skip_locked=True)
        )
        if decision is None:
            return False
        existing = session.scalar(
            select(SignalEvaluation.id).where(
                SignalEvaluation.decision_id == decision.id,
                SignalEvaluation.evaluation_version == decision.evaluation_version,
            )
        )
        if existing is not None:
            return True
        now = session.scalar(select(func.clock_timestamp()))
        version = session.get(AnalysisVersion, decision.evaluation_version)
        if version is None or version.manifest != manifests()["EVAL_V1"][1]:
            raise ValueError("UNSUPPORTED_EVALUATION_VERSION")
        delta = Decimal(version.manifest["delta"])
        deadline = decision.target_at + timedelta(hours=version.manifest["target_wait_hours"])
        evidence = dict(
            delta=str(delta),
            target_at=decision.target_at.isoformat(),
            deadline=deadline.isoformat(),
            snapshot_id=decision.snapshot_id,
            execution_mode=decision.execution_mode,
            late=decision.late,
        )
        reference = session.get(Candle, decision.reference_id)
        snapshot = session.get(AnalysisSnapshot, decision.snapshot_id)
        reference_price = snapshot.result["primary"]["reference_price"]
        evidence["reference_price"] = reference_price
        reason = None
        target = None
        pending_correction_ids = []
        outcome = None
        if not decision.eligible or decision.evaluation_status == "INVALID":
            reason = decision.evaluation_reason or "INVALID_INPUT"
        else:
            target = session.scalar(
                select(Candle).where(
                    Candle.symbol_id == reference.symbol_id,
                    Candle.interval == reference.interval,
                    Candle.open_time == decision.market_as_of,
                    Candle.end_time == decision.target_at,
                )
            )
            if target is not None:
                pending_correction_ids = list(
                    session.scalars(
                        select(CandleCorrection.id).where(
                            CandleCorrection.candle_id == target.id,
                            CandleCorrection.status == "PENDING_REVIEW",
                        )
                    )
                )
            pending = bool(pending_correction_ids)
            valid = (
                target is not None
                and target.quality == "VALID"
                and not pending
                and target.end_time - timedelta(seconds=CLOCK_SKEW_SECONDS)
                <= target.received_at
                <= deadline
                and target.received_at <= now
            )
            if valid:
                # The target may arrive by the deadline while the worker is offline;
                # a later scan must still evaluate that timely persisted candle.
                outcome = label_outcome(
                    Decimal(reference_price), target.close, decision.direction, delta
                )
            elif now < deadline:
                decision.evaluation_reason = (
                    "PENDING_TARGET_CORRECTION"
                    if pending
                    else "PENDING_TARGET_QUALITY"
                    if target is not None
                    else "MISSING_TARGET_DATA"
                )
                decision.next_evaluation_at = now + timedelta(seconds=5)
                return True
            else:
                reason = "INVALID_TARGET_DATA" if target is not None else "MISSING_TARGET_DATA"
        if target is not None:
            evidence["target"] = dict(
                candle_id=target.id,
                source_hash=target.source_hash,
                close=str(target.close),
                open_time=target.open_time.isoformat(),
                end_time=target.end_time.isoformat(),
                received_at=target.received_at.isoformat(),
                quality=target.quality,
                pending_correction_ids=pending_correction_ids,
            )
        result = SignalEvaluation(
            decision_id=decision.id,
            evaluation_version=decision.evaluation_version,
            status="EVALUATED" if outcome is not None else "INVALID",
            reason_code=reason,
            actual=outcome.actual if outcome else None,
            correct=outcome.correct if outcome else None,
            return_value=str(outcome.return_value) if outcome else None,
            target_candle_id=target.id if target else None,
            evidence=evidence,
            evaluated_at=func.clock_timestamp(),
        )
        session.add(result)
        decision.evaluation_status = result.status
        decision.evaluation_reason = reason
        session.flush()
        return True
