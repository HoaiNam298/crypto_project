from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import Job
from app.decisions.models import AnalysisSnapshot, SignalDecision
from app.decisions.versions import digest
from app.domain.analysis import Bar, analyze, higher_timeframe_context
from app.jobs import claim_job, finish_job
from app.management.versions import active_versions, validate_versions
from app.market.contexts import validate_context
from app.market.models import Candle, CandleCorrection, MarketSymbol


class LeaseLost(Exception):
    pass


class AnalysisPaused(Exception):
    pass


def json_value(value):
    if isinstance(value, (Decimal, datetime)):
        return value.isoformat() if isinstance(value, datetime) else str(value)
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return value


def _locked_job(session, claim):
    job = session.scalar(
        select(Job)
        .where(Job.id == claim["id"])
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now = session.scalar(select(func.clock_timestamp()))
    if (
        job is None
        or job.status != "RUNNING"
        or job.lease_token != claim["token"]
        or job.lease_until <= now
    ):
        raise LeaseLost()
    return job


def pin_versions(engine, claim):
    """Commit the selected version before computation, retaining it across retry/restart."""
    with Session(engine) as session, session.begin():
        job = _locked_job(session, claim)
        payload = dict(job.payload)
        if "analysis_versions" not in payload:
            payload["analysis_versions"] = active_versions(
                session,
                reference_at=datetime.fromisoformat(payload["reference_time"]),
                source_origin=payload["source_origin"],
            )
            job.payload = payload
        validate_versions(session, payload["analysis_versions"])


def _inputs(session, symbol_id, interval, as_of):
    rows = list(
        session.scalars(
            select(Candle)
            .where(
                Candle.symbol_id == symbol_id,
                Candle.interval == interval,
                Candle.end_time <= as_of,
            )
            .order_by(Candle.open_time.desc())
            .limit(250)
        )
    )[::-1]
    ids = [row.id for row in rows]
    pending = (
        set(
            session.scalars(
                select(CandleCorrection.candle_id).where(
                    CandleCorrection.candle_id.in_(ids),
                    CandleCorrection.status == "PENDING_REVIEW",
                )
            )
        )
        if ids
        else set()
    )
    bars = [
        Bar(
            row.open_time,
            row.end_time,
            row.open,
            row.high,
            row.low,
            row.close,
            row.volume,
            quality=row.quality,
            correction_pending=row.id in pending,
        )
        for row in rows
    ]
    evidence = [
        dict(
            candle_id=row.id,
            source_hash=row.source_hash,
            quote_volume=str(row.quote_volume),
            received_at=row.received_at.isoformat(),
            **json_value(asdict(bar)),
        )
        for row, bar in zip(rows, bars)
    ]
    return bars, evidence


def publication_timing(reference_at, received_at, generated_at, origin, delay=30):
    if origin not in {"STREAM", "BACKFILL"}:
        raise ValueError("UNSUPPORTED_SOURCE_ORIGIN")
    mode = "LIVE" if origin == "STREAM" else "REPLAY"
    received_delay = (received_at - reference_at).total_seconds()
    generation_delay = (generated_at - reference_at).total_seconds()
    late = mode == "LIVE" and not (0 <= received_delay <= delay and 0 <= generation_delay <= delay)
    return (
        mode,
        late,
        dict(
            received_delay_seconds=received_delay,
            generation_delay_seconds=generation_delay,
            live_deadline=(reference_at + timedelta(seconds=delay)).isoformat(),
        ),
    )


def persist_claim(engine, claim):
    """Snapshot, two strategy decisions and job completion are one fenced transaction."""
    with Session(engine) as session, session.begin():
        initial = session.get(Job, claim["id"])
        if initial is None:
            raise LeaseLost()
        reference = session.get(Candle, initial.payload["candle_id"])
        if reference is None:
            raise ValueError("REFERENCE_NOT_FOUND")
        # Same lock order as canonical/correction ingestion: symbol before job.
        symbol = session.scalar(
            select(MarketSymbol).where(MarketSymbol.id == reference.symbol_id).with_for_update()
        )
        if not symbol.supported or not symbol.eligible:
            raise AnalysisPaused()
        job = _locked_job(session, claim)
        payload = dict(job.payload)
        versions = payload["analysis_versions"]
        validate_versions(session, versions)
        if (
            payload["symbol_id"] != reference.symbol_id
            or payload["interval"] != reference.interval
            or datetime.fromisoformat(payload["reference_time"]) != reference.end_time
        ):
            raise ValueError("JOB_REFERENCE_MISMATCH")
        origin = payload["source_origin"]
        mode = "LIVE" if origin == "STREAM" else "REPLAY"
        existing = list(
            session.scalars(
                select(SignalDecision.id).where(
                    SignalDecision.reference_id == reference.id,
                    SignalDecision.strategy_version.in_(versions[:2]),
                    SignalDecision.execution_mode == mode,
                    SignalDecision.run_scope == "DEFAULT",
                )
            )
        )
        if existing:
            if len(existing) != 2:
                raise ValueError("INCOMPLETE_DECISION_PAIR")
        else:
            bars, evidence = _inputs(
                session, reference.symbol_id, reference.interval, reference.end_time
            )
            result = analyze(bars, interval=reference.interval, as_of=reference.end_time)
            hourly, hourly_evidence = (None, [])
            if reference.interval != "1h":
                hourly_bars, hourly_evidence = _inputs(
                    session, reference.symbol_id, "1h", reference.end_time
                )
                hourly = higher_timeframe_context(hourly_bars, as_of=reference.end_time)
            inputs = dict(
                exchange=symbol.exchange,
                market=symbol.market,
                symbol=symbol.symbol,
                interval=reference.interval,
                primary=evidence,
                hourly=hourly_evidence,
            )
            now = session.scalar(select(func.clock_timestamp()))
            snapshot = AnalysisSnapshot(
                reference_id=reference.id,
                algorithm_version=versions[2],
                input_hash=digest(inputs),
                inputs=inputs,
                result=json_value(
                    dict(primary=asdict(result), hourly=asdict(hourly) if hourly else None)
                ),
                computed_at=now,
            )
            session.add(snapshot)
            session.flush()
            generated_at = session.scalar(select(func.clock_timestamp()))
            mode, late, timing = publication_timing(
                reference.end_time, reference.received_at, generated_at, origin
            )
            quality = "INCOMPLETE" if not result.eligible else "STALE" if late else "FRESH"
            for key, decision in zip(versions[:2], (result.trend, result.baseline)):
                session.add(
                    SignalDecision(
                        reference_id=reference.id,
                        snapshot_id=snapshot.id,
                        strategy_version=key,
                        evaluation_version=versions[3],
                        execution_mode=mode,
                        run_scope="DEFAULT",
                        source_origin=origin,
                        direction=decision.direction,
                        reason_snapshot=json_value([asdict(reason) for reason in decision.reasons]),
                        eligible=result.eligible,
                        late=late,
                        effective=(
                            mode == "LIVE"
                            and not late
                            and result.eligible
                            and decision.direction != "ABSTAIN"
                        ),
                        quality_status=quality,
                        evaluation_status="PENDING" if result.eligible else "INVALID",
                        evaluation_reason=None if result.eligible else "INVALID_INPUT",
                        evidence_status="EXPERIMENTAL",
                        reference_open_time=reference.open_time,
                        market_as_of=reference.end_time,
                        received_at=reference.received_at,
                        generated_at=generated_at,
                        target_at=result.target_at,
                        timing=timing,
                    )
                )
            session.flush()
        now = session.scalar(select(func.clock_timestamp()))
        if job.lease_until <= now:
            raise LeaseLost()
        job.status, job.error_code = "SUCCESS", None
        job.lease_token = job.lease_until = job.claimed_by = None
        job.updated_at = now


def process_one(engine, worker_id, *, symbol=None, interval=None):
    scope = None
    if symbol is not None or interval is not None:
        validate_context(symbol, interval)
        with Session(engine) as session:
            symbol_id = session.scalar(
                select(MarketSymbol.id).where(
                    MarketSymbol.symbol == symbol,
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                )
            )
        if symbol_id is None:
            return False
        scope = {"symbol_id": symbol_id, "interval": interval}
    claim = claim_job(
        engine, "ANALYZE_CANDLE", worker_id, prioritize_stream=True, payload_scope=scope
    )
    if claim is None:
        return False
    try:
        pin_versions(engine, claim)
        persist_claim(engine, claim)
    except LeaseLost:
        pass  # The current lease holder owns recovery; never acknowledge its job.
    except AnalysisPaused:
        finish_job(engine, claim["id"], claim["token"], error_code="SYMBOL_PAUSED")
    except (ValueError, KeyError, TypeError):
        finish_job(
            engine, claim["id"], claim["token"], error_code="ANALYSIS_INPUT_OR_VERSION_ERROR"
        )
    return True
