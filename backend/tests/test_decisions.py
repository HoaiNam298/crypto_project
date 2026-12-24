from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.database import Job
from app.decisions import service
from app.decisions.models import ActiveStrategy, AnalysisSnapshot, AnalysisVersion, SignalDecision
from app.decisions.service import (
    LeaseLost,
    persist_claim,
    pin_versions,
    process_one,
    publication_timing,
)
from app.decisions.versions import digest, seed_versions
from app.jobs import claim_job
from app.market.models import Candle, CandleCorrection, MarketSymbol
from app.market.normalize import normalize_symbol
from app.market.storage import store_candles
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_domain import bars
from test_market import symbol


def prepared(migrated_db, *, count=250, origin="BACKFILL", reference_end=None):
    _, engine = migrated_db
    seed_versions(engine)
    with Session(engine) as session, session.begin():
        item = MarketSymbol(**normalize_symbol(symbol("BTCUSDT"), 1798070400000, {"COIN"}, set()))
        session.add(item)
        session.flush()
        symbol_id = item.id
    values = []
    data = bars(count)
    shift = reference_end - data[-1].end_time if reference_end else timedelta(0)
    for i, bar in enumerate(data):
        values.append(
            dict(
                symbol_id=symbol_id,
                interval="15m",
                open_time=bar.open_time + shift,
                end_time=bar.end_time + shift,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                quote_volume=Decimal(100),
                source_hash=f"{i:064x}",
                quality="VALID",
            )
        )
    store_candles(engine, values, origin=origin)
    with Session(engine) as session, session.begin():
        last = session.scalar(select(Candle).order_by(Candle.id.desc()))
        reference_id = last.id
        session.execute(
            update(Job)
            .where(Job.job_key != f"analyze:candle:{reference_id}")
            .values(status="CANCELED")
        )
    return engine, reference_id


def count_rows(engine, model):
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(model))


def test_analysis_claim_prioritizes_latest_stream_over_backfill(migrated_db):
    _, engine = migrated_db
    with Session(engine) as session, session.begin():
        for key, origin in (
            ("old-live", "STREAM"),
            ("new-live", "STREAM"),
            ("newest-backfill", "BACKFILL"),
        ):
            session.add(Job(job_key=key, kind="ANALYZE_CANDLE", payload={"source_origin": origin}))
    claim = claim_job(engine, "ANALYZE_CANDLE", "test", prioritize_stream=True)
    with Session(engine) as session:
        assert session.get(Job, claim["id"]).job_key == "new-live"


@pytest.mark.parametrize("offset,late", [(30, False), (30.001, True), (-0.001, True)])
def test_publication_deadline_and_replay(offset, late):
    reference = datetime(2026, 1, 1, tzinfo=UTC)
    generated = reference + timedelta(seconds=offset)
    mode, result, _ = publication_timing(reference, reference, generated, "STREAM")
    assert mode == "LIVE" and result == late
    assert publication_timing(reference, reference, generated, "BACKFILL")[:2] == ("REPLAY", False)
    assert publication_timing(reference, reference + timedelta(seconds=31), generated, "STREAM")[1]


def test_atomic_pair_idempotence_and_database_immutability(migrated_db):
    engine, reference_id = prepared(migrated_db)
    for _ in range(3):
        with Session(engine) as session, session.begin():
            session.execute(
                update(Job)
                .where(Job.job_key == f"analyze:candle:{reference_id}")
                .values(status="QUEUED")
            )
        assert process_one(engine, "test-worker")
    assert count_rows(engine, SignalDecision) == 2
    assert count_rows(engine, AnalysisSnapshot) == 1
    with Session(engine) as session:
        decisions = list(session.scalars(select(SignalDecision)))
        snapshot = session.scalar(select(AnalysisSnapshot))
        assert all(d.execution_mode == "REPLAY" and not d.effective for d in decisions)
        assert all(d.eligible and d.evaluation_status == "PENDING" for d in decisions)
        assert all(d.evidence_status == "EXPERIMENTAL" for d in decisions)
        assert len(snapshot.inputs["primary"]) == 250
        assert snapshot.input_hash == digest(snapshot.inputs)
        assert snapshot.result["primary"]["as_of"] == decisions[0].market_as_of.isoformat()
        assert session.scalar(select(Job.status).where(Job.status != "CANCELED")) == "SUCCESS"
    for statement in (
        update(SignalDecision).values(direction="UP"),
        delete(SignalDecision),
        update(AnalysisSnapshot).values(input_hash="changed"),
        delete(AnalysisSnapshot),
        update(AnalysisVersion).values(manifest={}),
    ):
        with pytest.raises(DBAPIError), engine.begin() as connection:
            connection.execute(statement)
    with Session(engine) as session, session.begin():
        original = session.scalar(select(SignalDecision))
        duplicate = {
            column.name: getattr(original, column.name)
            for column in SignalDecision.__table__.columns
            if column.name != "id"
        }
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(SignalDecision.__table__.insert().values(**duplicate))


def test_stream_backlog_stays_live_late_and_input_missing_is_invalid(migrated_db):
    engine, _ = prepared(migrated_db, count=249, origin="STREAM")
    assert process_one(engine, "test-worker")
    with Session(engine) as session:
        decisions = list(session.scalars(select(SignalDecision)))
        assert len(decisions) == 2
        for decision in decisions:
            assert decision.execution_mode == "LIVE" and decision.late
            assert not decision.effective and not decision.eligible
            assert decision.direction == "ABSTAIN"
            assert decision.quality_status == "INCOMPLETE"
            assert decision.evaluation_status == "INVALID"
            assert decision.evaluation_reason == "INVALID_INPUT"


def test_database_stamps_real_publication_time_and_blocks_backdated_live(migrated_db):
    engine, _ = prepared(migrated_db)
    assert process_one(engine, "test-worker")
    with Session(engine) as session, session.begin():
        original = session.scalar(select(SignalDecision))
        values = {
            c.name: getattr(original, c.name)
            for c in SignalDecision.__table__.columns
            if c.name != "id"
        }
        values.update(
            execution_mode="LIVE",
            source_origin="STREAM",
            direction="UP",
            late=False,
            effective=True,
            quality_status="FRESH",
            received_at=original.market_as_of,
            generated_at=original.market_as_of + timedelta(seconds=1),
        )
        new_id = session.scalar(
            SignalDecision.__table__.insert().values(**values).returning(SignalDecision.id)
        )
    with Session(engine) as session:
        stored = session.get(SignalDecision, new_id)
        assert stored.generated_at > stored.market_as_of + timedelta(seconds=30)
        assert stored.late and not stored.effective and stored.quality_status == "STALE"


def test_rollback_then_retry_retains_pinned_versions(migrated_db, monkeypatch):
    engine, _ = prepared(migrated_db)
    original = service.publication_timing

    def fail(*args, **kwargs):
        raise ValueError("INJECTED_AFTER_SNAPSHOT_FLUSH")

    monkeypatch.setattr(service, "publication_timing", fail)
    assert process_one(engine, "worker-a")
    assert count_rows(engine, AnalysisSnapshot) == count_rows(engine, SignalDecision) == 0
    with Session(engine) as session, session.begin():
        job = session.scalar(select(Job).where(Job.status != "CANCELED"))
        assert job.status == "QUEUED" and "analysis_versions" in job.payload
        job.available_at = datetime.now(UTC) - timedelta(seconds=1)
        session.get(ActiveStrategy, "TREND").version_key = "BASE_PREV_RETURN_V1"
    monkeypatch.setattr(service, "publication_timing", original)
    assert process_one(engine, "worker-b")
    assert count_rows(engine, SignalDecision) == 2
    with Session(engine) as session:
        assert set(session.scalars(select(SignalDecision.strategy_version))) == {
            "TREND_V1",
            "BASE_PREV_RETURN_V1",
        }


def test_expired_worker_cannot_publish_after_reclaim(migrated_db):
    engine, _ = prepared(migrated_db)
    old = claim_job(engine, "ANALYZE_CANDLE", "old")
    pin_versions(engine, old)
    with Session(engine) as session, session.begin():
        session.get(Job, old["id"]).lease_until = datetime.now(UTC) - timedelta(seconds=1)
    new = claim_job(engine, "ANALYZE_CANDLE", "new")
    with pytest.raises(LeaseLost):
        persist_claim(engine, old)
    assert count_rows(engine, SignalDecision) == 0
    pin_versions(engine, new)
    persist_claim(engine, new)
    assert count_rows(engine, SignalDecision) == 2


def test_correction_preserves_original_snapshot_and_blocks_new_inputs(migrated_db):
    engine, reference_id = prepared(migrated_db)
    assert process_one(engine, "test-worker")
    with Session(engine) as session, session.begin():
        snapshot = session.scalar(select(AnalysisSnapshot))
        original_hash = snapshot.input_hash
        reference = session.get(Candle, reference_id)
        session.add(
            CandleCorrection(
                candle_id=reference_id,
                incoming_hash="f" * 64,
                original_hash=reference.source_hash,
                incoming_values={"close": "999"},
                status="PENDING_REVIEW",
            )
        )
        # A distinct observed LIVE decision must see the pending correction.
        payload = dict(session.scalar(select(Job.payload).where(Job.status == "SUCCESS")))
        payload["source_origin"] = "STREAM"
        session.add(Job(job_key="test:independent-live", kind="ANALYZE_CANDLE", payload=payload))
    assert process_one(engine, "test-worker")
    with Session(engine) as session:
        original = session.scalar(select(AnalysisSnapshot).order_by(AnalysisSnapshot.id))
        assert original.input_hash == original_hash
        assert original.inputs["primary"][-1]["correction_pending"] is False
        later = session.scalar(select(AnalysisSnapshot).order_by(AnalysisSnapshot.id.desc()))
        assert later.inputs["primary"][-1]["correction_pending"] is True
        new_decisions = list(
            session.scalars(select(SignalDecision).where(SignalDecision.execution_mode == "LIVE"))
        )
        assert all(not d.eligible and d.evaluation_status == "INVALID" for d in new_decisions)


def test_unsupported_active_version_fails_without_fake_success(migrated_db):
    engine, _ = prepared(migrated_db)
    with Session(engine) as session, session.begin():
        session.get(ActiveStrategy, "TREND").version_key = "BASE_PREV_RETURN_V1"
    assert process_one(engine, "test-worker")
    with Session(engine) as session:
        job = session.scalar(select(Job).where(Job.status != "CANCELED"))
        assert job.status == "QUEUED" and job.error_code == "ANALYSIS_INPUT_OR_VERSION_ERROR"
    assert count_rows(engine, SignalDecision) == 0
