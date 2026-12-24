from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from app.database import Job
from app.jobs import claim_job, finish_job
from app.main import create_app
from app.market.health import source_health
from app.market.ingestion import connection_state, process_event
from app.market.live import leadership
from app.market.models import Candle, CurrentCandle, MarketSymbol, SyncState
from app.market.normalize import HISTORY_KEY, STEP_MS, timestamp
from app.market.provider import ProviderError
from app.market.recovery import recover_once
from app.market.sync import run_sync
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_market import FakeProvider


def event(start, *, closed=False, event_ms=None):
    end = start + STEP_MS
    return dict(
        e="kline",
        s="BTCUSDT",
        E=event_ms or (end + 1000 if closed else start + 5000),
        k=dict(
            s="BTCUSDT",
            i="15m",
            t=start,
            T=end - 1,
            x=closed,
            o="10",
            h="12",
            l="9",
            c="11",
            v="1",
            q="11",
            L=100,
        ),
    )


def send(engine, settings, message):
    return process_event(engine, message, settings, received_at=timestamp(message["E"] + 100))


def test_preview_order_close_duplicates_and_api_merge(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    run_sync(engine, feed, settings, bars=3)
    start = feed.now // STEP_MS * STEP_MS
    draft = event(start)
    assert send(engine, settings, draft)["updated"]
    older = event(start, event_ms=draft["E"] - 1000)
    older["k"]["c"] = "10.5"
    assert not send(engine, settings, older)["updated"]
    with Session(engine) as session:
        assert session.scalar(select(CurrentCandle)).close == 11
        assert session.scalar(select(func.count()).select_from(Job)) == 3
    with TestClient(create_app(settings)) as client:
        body = client.get("/api/v1/symbols/BTCUSDT/candles?limit=3").json()
        assert len(body["data"]) == 3 and body["data"][-1]["closed"] is False
        assert len({r["open_time"] for r in body["data"]}) == 3
        assert all(
            r["closed"]
            for r in client.get("/api/v1/symbols/BTCUSDT/candles?include_current=false").json()[
                "data"
            ]
        )
    final = event(start, closed=True)
    for _ in range(3):
        send(engine, settings, final)
    assert not send(engine, settings, draft)["updated"]
    with Session(engine) as session:
        saved_watermark = session.get(SyncState, HISTORY_KEY).watermark
    late = event(start - STEP_MS, closed=True)
    late["k"]["v"], late["k"]["q"] = "0.12345678", "1.23456789"
    send(engine, settings, late)
    with Session(engine) as session:
        assert session.get(SyncState, HISTORY_KEY).watermark == saved_watermark
        assert session.scalar(select(func.count()).select_from(Candle)) == 4
        assert session.scalar(select(func.count()).select_from(CurrentCandle)) == 0
        assert session.scalar(select(func.count()).select_from(Job)) == 4
        assert (
            session.scalar(select(func.count()).select_from(Job).where(Job.status == "SUCCESS"))
            == 0
        )


def test_candle_and_job_rollback_together(migrated_db, monkeypatch):
    settings, engine = migrated_db
    feed = FakeProvider()
    run_sync(engine, feed, settings, bars=2)
    start = feed.now // STEP_MS * STEP_MS
    draft = event(start)
    send(engine, settings, draft)

    def fail(*args, **kwargs):
        raise RuntimeError("SIMULATED_QUEUE_FAILURE")

    monkeypatch.setattr("app.market.storage.enqueue_analysis", fail)
    with pytest.raises(RuntimeError, match="SIMULATED_QUEUE_FAILURE"):
        send(engine, settings, event(start, closed=True))
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 2
        assert session.scalar(select(func.count()).select_from(Job)) == 2
        assert session.scalar(select(func.count()).select_from(CurrentCandle)) == 1


def test_simulated_five_minute_outage_crossing_close_and_recovery(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    # Two minutes before a boundary, then three minutes after it: five-minute outage.
    feed.now = feed.now // STEP_MS * STEP_MS + STEP_MS - 120000
    run_sync(engine, feed, settings, bars=3)
    connection_state(engine, "DISCONNECTED", received_at=timestamp(feed.now))
    feed.now += 300000
    with Session(engine) as session:
        assert (
            source_health(session, settings, now=timestamp(feed.now))["quality_status"]
            == "INCOMPLETE"
        )
    result = recover_once(engine, feed, settings)
    assert result["missing"] == 0 and result["inserted"] == 1
    assert recover_once(engine, feed, settings)["inserted"] == 0
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 4
        assert session.scalar(select(func.count()).select_from(Job)) == 4
        assert all(j.payload["execution_mode"] == "REPLAY" for j in session.scalars(select(Job)))
    connection_state(engine, "CONNECTED", received_at=timestamp(feed.now), source_ms=feed.now)
    with Session(engine) as session:
        assert (
            source_health(session, settings, now=timestamp(feed.now))["quality_status"] == "FRESH"
        )
        assert (
            source_health(session, settings, now=timestamp(feed.now + 31000))["quality_status"]
            == "STALE"
        )


def test_claim_is_atomic_and_expired_worker_is_fenced(migrated_db):
    _, engine = migrated_db
    with Session(engine) as session, session.begin():
        session.add(Job(job_key="claim-test", kind="TEST", payload={}, status="QUEUED", attempts=0))
    with ThreadPoolExecutor(max_workers=3) as pool:
        claims = list(pool.map(lambda n: claim_job(engine, "TEST", str(n)), range(3)))
    winners = [claim for claim in claims if claim]
    assert len(winners) == 1
    old = winners[0]
    with engine.begin() as connection:
        connection.execute(
            update(Job)
            .where(Job.id == old["id"])
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    new = claim_job(engine, "TEST", "replacement")
    assert new["attempts"] == 2 and new["token"] != old["token"]
    assert not finish_job(engine, old["id"], old["token"])
    assert finish_job(engine, new["id"], new["token"])
    assert claim_job(engine, "TEST", "third") is None


def test_retry_limit_and_single_ingest_leader(migrated_db):
    _, engine = migrated_db
    with leadership(engine) as first:
        assert first is not None
        with leadership(engine) as second:
            assert second is None
    with leadership(engine) as replacement:
        assert replacement is not None
    with Session(engine) as session, session.begin():
        session.add(
            Job(job_key="retry-limit", kind="TEST", payload={}, status="QUEUED", attempts=0)
        )
    claim = claim_job(engine, "TEST", "worker", max_attempts=1)
    assert finish_job(
        engine, claim["id"], claim["token"], error_code="HANDLER_ERROR", max_attempts=1
    )
    with Session(engine) as session:
        assert session.get(Job, claim["id"]).status == "FAILED"


def test_invalid_stream_identity_and_preview_create_no_analysis(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    run_sync(engine, feed, settings, bars=2)
    invalid = event(feed.now // STEP_MS * STEP_MS)
    invalid["k"]["x"] = "false"
    with pytest.raises(ValueError, match="INVALID_EVENT_IDENTITY"):
        send(engine, settings, invalid)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(CurrentCandle)) == 0
        assert session.scalar(select(func.count()).select_from(Job)) == 2


def test_recovery_does_not_reenable_disabled_symbol(migrated_db):
    settings, engine = migrated_db
    feed = FakeProvider()
    run_sync(engine, feed, settings, bars=2)
    with engine.begin() as connection:
        connection.execute(
            update(MarketSymbol).where(MarketSymbol.symbol == "BTCUSDT").values(supported=False)
        )
    feed.requests.clear()
    with pytest.raises(ProviderError, match="HISTORY_SYMBOL_NOT_SUPPORTED"):
        recover_once(engine, feed, settings)
    assert feed.requests == []
