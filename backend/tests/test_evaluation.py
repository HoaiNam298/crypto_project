from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest
from app.decisions import evaluator
from app.decisions.evaluator import evaluate_one
from app.decisions.models import SignalDecision, SignalEvaluation
from app.decisions.service import process_one
from app.domain.evaluation import label_outcome
from app.market.models import Candle, CandleCorrection
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_decisions import prepared

D = Decimal


@pytest.mark.parametrize(
    "target,actual",
    [
        ("99.899999", "DOWN"),
        ("99.9", "FLAT"),
        ("100", "FLAT"),
        ("100.1", "FLAT"),
        ("100.100001", "UP"),
    ],
)
@pytest.mark.parametrize("direction", ["UP", "DOWN", "ABSTAIN"])
def test_labels_exact_boundaries_and_abstain(target, actual, direction):
    with localcontext() as ctx:
        ctx.prec = 6
        outcome = label_outcome(D(100), D(target), direction, D("0.001"))
    assert outcome.actual == actual
    assert outcome.correct == (None if direction == "ABSTAIN" else direction == actual)
    with localcontext() as ctx:
        ctx.prec = 50
        assert outcome.return_value == (D(target) - 100) / 100


@pytest.mark.parametrize(
    "reference,target,delta",
    [
        ("0", "100", "0.001"),
        ("100", "NaN", "0.001"),
        ("100", "100", "-0.1"),
    ],
)
def test_invalid_numbers_are_not_scored(reference, target, delta):
    with pytest.raises(ValueError):
        label_outcome(D(reference), D(target), "UP", D(delta))


def recent_reference():
    now = datetime.now(UTC)
    return now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)


def setup_decisions(migrated_db, **kwargs):
    engine, reference_id = prepared(migrated_db, **kwargs)
    assert process_one(engine, "analysis-test")
    return engine, reference_id


def add_target(engine, reference_id, *, timely=True, correction=False, interval="15m"):
    with Session(engine) as session, session.begin():
        reference = session.get(Candle, reference_id)
        end = reference.end_time + timedelta(minutes=15)
        target = Candle(
            symbol_id=reference.symbol_id,
            interval=interval,
            open_time=reference.end_time,
            end_time=end,
            open=reference.close,
            high=reference.close + 1,
            low=reference.close - 1,
            close=reference.close,
            volume=D(10),
            quote_volume=D(100),
            source_hash="a" * 64,
            quality="VALID",
            received_at=end + timedelta(seconds=1) if timely else datetime.now(UTC),
        )
        session.add(target)
        session.flush()
        if correction:
            session.add(
                CandleCorrection(
                    candle_id=target.id,
                    incoming_hash="b" * 64,
                    original_hash=target.source_hash,
                    incoming_values={"close": "999"},
                    status="PENDING_REVIEW",
                )
            )
        return target.id


def scan_pair(engine):
    assert evaluate_one(engine)
    assert evaluate_one(engine)


def retry_now(engine):
    with Session(engine) as session, session.begin():
        session.execute(
            update(SignalDecision)
            .where(SignalDecision.evaluation_status == "PENDING")
            .values(next_evaluation_at=datetime.now(UTC) - timedelta(seconds=1))
        )


def test_timely_target_evaluated_after_worker_restart_and_is_immutable(migrated_db):
    engine, reference_id = setup_decisions(migrated_db)
    target_id = add_target(engine, reference_id)
    with Session(engine) as session:
        originals = {
            d.id: (d.direction, d.generated_at, d.target_at, d.quality_status)
            for d in session.scalars(select(SignalDecision))
        }
    scan_pair(engine)
    assert not evaluate_one(engine)
    with Session(engine) as session:
        results = list(session.scalars(select(SignalEvaluation)))
        assert len(results) == 2
        for result in results:
            decision = session.get(SignalDecision, result.decision_id)
            assert result.actual == "FLAT" and result.return_value == "0"
            assert result.correct == (None if decision.direction == "ABSTAIN" else False)
            assert result.target_candle_id == target_id
            assert result.status == decision.evaluation_status == "EVALUATED"
            assert (
                decision.direction,
                decision.generated_at,
                decision.target_at,
                decision.quality_status,
            ) == originals[decision.id]
    for stmt in (update(SignalEvaluation).values(actual="UP"), delete(SignalEvaluation)):
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(stmt)
    with Session(engine) as session:
        result = session.scalar(select(SignalEvaluation))
        values = {
            c.name: getattr(result, c.name)
            for c in SignalEvaluation.__table__.columns
            if c.name != "id"
        }
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(SignalEvaluation.__table__.insert().values(**values))


def test_future_target_not_evaluated_and_pending_recovers(migrated_db):
    engine, reference_id = setup_decisions(migrated_db, reference_end=recent_reference())
    assert not evaluate_one(engine)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 0
        assert set(session.scalars(select(SignalDecision.evaluation_status))) == {"PENDING"}


def test_missing_before_deadline_then_target_recovers(migrated_db):
    engine, reference_id = setup_decisions(
        migrated_db, reference_end=recent_reference() - timedelta(minutes=30)
    )
    scan_pair(engine)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 0
        assert set(session.scalars(select(SignalDecision.evaluation_reason))) == {
            "MISSING_TARGET_DATA"
        }
    add_target(engine, reference_id)
    retry_now(engine)
    scan_pair(engine)
    with Session(engine) as session:
        assert set(session.scalars(select(SignalEvaluation.status))) == {"EVALUATED"}


def test_missing_expires_and_late_backfill_cannot_rewrite_result(migrated_db):
    engine, reference_id = setup_decisions(migrated_db)
    scan_pair(engine)
    add_target(engine, reference_id, timely=False)
    assert not evaluate_one(engine)
    with Session(engine) as session:
        for result in session.scalars(select(SignalEvaluation)):
            assert result.status == "INVALID" and result.reason_code == "MISSING_TARGET_DATA"
            assert result.correct is None and result.actual is None


def test_wrong_interval_and_pending_correction_not_valid_targets(migrated_db):
    engine, reference_id = setup_decisions(
        migrated_db, reference_end=recent_reference() - timedelta(minutes=30)
    )
    add_target(engine, reference_id, interval="1h")
    scan_pair(engine)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 0
    add_target(engine, reference_id, correction=True)
    retry_now(engine)
    scan_pair(engine)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 0
        assert set(session.scalars(select(SignalDecision.evaluation_reason))) == {
            "PENDING_TARGET_CORRECTION"
        }


def test_late_target_is_invalid_not_a_loss(migrated_db):
    engine, reference_id = setup_decisions(migrated_db)
    add_target(engine, reference_id, timely=False)
    scan_pair(engine)
    with Session(engine) as session:
        for result in session.scalars(select(SignalEvaluation)):
            assert result.status == "INVALID" and result.correct is None
            assert result.evidence["target"]["received_at"] > result.evidence["deadline"]


@pytest.mark.parametrize("offset,status", [(0, "EVALUATED"), (1, "INVALID")])
def test_target_received_exactly_at_deadline_or_one_microsecond_late(migrated_db, offset, status):
    reference_end = recent_reference() - timedelta(hours=24, minutes=15)
    engine, reference_id = setup_decisions(migrated_db, reference_end=reference_end)
    target_id = add_target(engine, reference_id)
    with Session(engine) as session, session.begin():
        target = session.get(Candle, target_id)
        target.received_at = target.end_time + timedelta(hours=24, microseconds=offset)
    scan_pair(engine)
    with Session(engine) as session:
        assert set(session.scalars(select(SignalEvaluation.status))) == {status}


def test_target_correction_at_expiry_is_invalid_without_a_directional_loss(migrated_db):
    engine, reference_id = setup_decisions(migrated_db)
    add_target(engine, reference_id, correction=True)
    scan_pair(engine)
    with Session(engine) as session:
        for result in session.scalars(select(SignalEvaluation)):
            assert result.status == "INVALID" and result.reason_code == "INVALID_TARGET_DATA"
            assert result.correct is None and result.actual is None


@pytest.mark.parametrize("early_seconds,status", [(0.031, "EVALUATED"), (6, "INVALID")])
def test_closed_target_reception_clock_skew(migrated_db, early_seconds, status):
    engine, reference_id = setup_decisions(migrated_db)
    target_id = add_target(engine, reference_id)
    with Session(engine) as session, session.begin():
        target = session.get(Candle, target_id)
        target.received_at = target.end_time - timedelta(seconds=early_seconds)
    scan_pair(engine)
    with Session(engine) as session:
        assert set(session.scalars(select(SignalEvaluation.status))) == {status}


def test_invalid_input_gets_audit_record_without_directional_score(migrated_db):
    engine, _ = setup_decisions(migrated_db, count=249)
    scan_pair(engine)
    with Session(engine) as session:
        for result in session.scalars(select(SignalEvaluation)):
            assert result.status == "INVALID" and result.reason_code == "INVALID_INPUT"
            assert result.actual is None and result.correct is None


def test_concurrent_evaluators_and_rollback(migrated_db, monkeypatch):
    engine, reference_id = setup_decisions(migrated_db)
    add_target(engine, reference_id)
    original = evaluator.label_outcome

    def fail(*args, **kwargs):
        raise ValueError("INJECTED_EVALUATOR_FAILURE")

    monkeypatch.setattr(evaluator, "label_outcome", fail)
    with pytest.raises(ValueError):
        evaluate_one(engine)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 0
        assert set(session.scalars(select(SignalDecision.evaluation_status))) == {"PENDING"}
    monkeypatch.setattr(evaluator, "label_outcome", original)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: evaluate_one(engine), range(3)))
    while evaluate_one(engine):
        pass
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 2
