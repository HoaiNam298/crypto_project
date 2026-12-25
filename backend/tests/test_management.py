import asyncio
from datetime import datetime, timedelta

import pytest
from app.database import Job
from app.decisions.models import SignalDecision
from app.decisions.service import persist_claim, pin_versions, process_one
from app.decisions.versions import seed_versions
from app.jobs import claim_job, finish_job
from app.management.models import AuditLog, StrategyRevision
from app.management.versions import active_versions
from app.market.models import Candle, MarketSymbol
from app.market.storage import store_candles
from app.market.sync import sync_symbols
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_auth import ADMIN_EMAIL, ORIGIN, login
from test_auth import auth_app as auth_app
from test_decisions import prepared
from test_evaluation import add_target, recent_reference
from test_market import FakeProvider


@pytest.fixture
def workspace(auth_app):
    app, engine, settings = auth_app
    seed_versions(engine)
    provider = FakeProvider()
    sync_symbols(engine, provider, provider.now, settings)
    return app, engine, settings


def signed(client, email=None):
    response = login(client, *([email] if email else []))
    assert response.status_code == 200
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def test_watchlist_idempotent_private_and_never_enables_ingestion(workspace):
    app, engine, _ = workspace
    with TestClient(app, base_url=ORIGIN) as user, TestClient(app, base_url=ORIGIN) as other:
        assert user.get("/api/v1/watchlist").status_code == 401
        headers = signed(user)
        assert user.post("/api/v1/watchlist", json={"symbol": "AAAUSDT"}).status_code == 403
        a = user.post("/api/v1/watchlist", json={"symbol": "AAAUSDT"}, headers=headers)
        b = user.post("/api/v1/watchlist", json={"symbol": "AAAUSDT"}, headers=headers)
        assert a.status_code == 201 and a.json()["data"]["id"] == b.json()["data"]["id"]
        item = a.json()["data"]["id"]
        assert len(user.get("/api/v1/watchlist").json()["data"]) == 1
        other_headers = signed(other, ADMIN_EMAIL)
        assert other.get("/api/v1/watchlist").json()["data"] == []
        assert other.delete(f"/api/v1/watchlist/{item}", headers=other_headers).status_code == 404
        with Session(engine) as s, s.begin():
            symbol = s.scalar(select(MarketSymbol).where(MarketSymbol.symbol == "AAAUSDT"))
            assert not symbol.supported
            assert s.scalar(select(func.count()).select_from(Job)) == 0
            symbol.eligible = False
            symbol.status = "BREAK"
        data = user.get("/api/v1/watchlist").json()["data"][0]
        assert not data["eligible"] and data["status"] == "BREAK"
        assert (
            user.post("/api/v1/watchlist", json={"symbol": "AAAUSDT"}, headers=headers).status_code
            == 422
        )
        assert user.delete(f"/api/v1/watchlist/{item}", headers=headers).status_code == 200
        assert user.get("/api/v1/watchlist").json()["data"] == []
        assert (
            user.get("/api/v1/symbols", params={"q": "BTC"}).json()["data"][0]["symbol"]
            == "BTCUSDT"
        )
        assert user.get("/api/v1/symbols", params={"q": "%"}).json()["data"] == []


def test_admin_symbol_control_initialization_sync_and_audit(workspace):
    app, engine, _ = workspace
    with TestClient(app, base_url=ORIGIN) as client:
        headers = signed(client)
        for path in (
            "/api/v1/admin/symbols",
            "/api/v1/admin/versions",
            "/api/v1/admin/jobs",
            "/api/v1/admin/audit",
        ):
            assert client.get(path).status_code == 403
        headers = signed(client, ADMIN_EMAIL)
        rows = client.get("/api/v1/admin/symbols").json()["data"]
        assert {r["initialization_status"] for r in rows} == {"INITIALIZING"}
        assert (
            client.put(
                "/api/v1/admin/symbols/BTCUSDT/analysis", json={"enabled": False}, headers=headers
            ).status_code
            == 200
        )
        body = {"interval": "15m", "idempotency_key": "sync-fixture-00001"}
        assert (
            client.post(
                "/api/v1/admin/symbols/BTCUSDT/sync", json=body, headers=headers
            ).status_code
            == 409
        )
        assert (
            client.get("/api/v1/admin/symbols").json()["data"][0]["initialization_status"] == "OFF"
        )
        assert (
            client.put(
                "/api/v1/admin/symbols/AAAUSDT/analysis", json={"enabled": True}, headers=headers
            ).status_code
            == 422
        )
        client.put(
            "/api/v1/admin/symbols/BTCUSDT/analysis", json={"enabled": True}, headers=headers
        )
        a = client.post("/api/v1/admin/symbols/BTCUSDT/sync", json=body, headers=headers)
        b = client.post("/api/v1/admin/symbols/BTCUSDT/sync", json=body, headers=headers)
        assert a.status_code == 202 and a.json()["data"]["id"] == b.json()["data"]["id"]
        assert (
            client.post(
                "/api/v1/admin/symbols/ETHUSDT/sync", json=body, headers=headers
            ).status_code
            == 409
        )
        audit = client.get("/api/v1/admin/audit").json()
        assert audit["meta"]["total"] == 3
        assert (
            client.get(
                "/api/v1/admin/jobs", params={"status": "QUEUED", "kind": "SYNC_CONTEXT"}
            ).json()["meta"]["total"]
            == 1
        )
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(AuditLog).values(after={}))


def test_deployment_aliases_keep_formula_history_and_pinned_jobs(auth_app, migrated_db):
    app, engine, _ = auth_app
    engine, reference = prepared(
        migrated_db, reference_end=recent_reference() - timedelta(minutes=30)
    )
    claim = claim_job(engine, "ANALYZE_CANDLE", "pin-before-deploy")
    pin_versions(engine, claim)
    with TestClient(app, base_url=ORIGIN) as client:
        headers = signed(client, ADMIN_EMAIL)
        body = {"key": "TREND_V1_DEPLOY_2", "template": "TREND_V1"}
        assert (
            client.post(
                "/api/v1/admin/versions", json={**body, "params": {}}, headers=headers
            ).status_code
            == 422
        )
        assert client.post("/api/v1/admin/versions", json=body, headers=headers).status_code == 201
        assert client.post("/api/v1/admin/versions", json=body, headers=headers).status_code == 201
        assert (
            client.post(
                "/api/v1/admin/versions/TREND_V1_DEPLOY_2/activate",
                json={"effective_from": "2020-01-01T00:00:00Z"},
                headers=headers,
            ).status_code
            == 422
        )
        changed = client.post("/api/v1/admin/versions/TREND_V1_DEPLOY_2/activate", headers=headers)
        assert changed.status_code == 200
        effective = datetime.fromisoformat(changed.json()["data"]["effective_from"])
        with Session(engine) as s:
            assert (
                active_versions(
                    s, reference_at=effective - timedelta(seconds=1), source_origin="STREAM"
                )[0]
                == "TREND_V1"
            )
            assert (
                active_versions(
                    s, reference_at=effective + timedelta(seconds=1), source_origin="STREAM"
                )[0]
                == "TREND_V1_DEPLOY_2"
            )
            assert (
                active_versions(
                    s, reference_at=effective - timedelta(days=2), source_origin="BACKFILL"
                )[0]
                == "TREND_V1_DEPLOY_2"
            )
        persist_claim(engine, claim)
        with Session(engine) as s:
            keys = set(
                s.scalars(
                    select(SignalDecision.strategy_version).where(
                        SignalDecision.reference_id == reference
                    )
                )
            )
            assert keys == {"TREND_V1", "BASE_PREV_RETURN_V1"}
            last = s.get(Candle, reference)
            values = {
                k: getattr(last, k)
                for k in (
                    "symbol_id",
                    "interval",
                    "open",
                    "high",
                    "low",
                    "close",
                    "volume",
                    "quote_volume",
                    "quality",
                )
            }
            values.update(
                open_time=last.end_time,
                end_time=last.end_time + timedelta(minutes=15),
                source_hash="f" * 64,
            )
        store_candles(engine, [values], origin="BACKFILL")
        assert process_one(engine, "after-deploy")
        data = client.get(
            "/api/v1/symbols/BTCUSDT/analysis",
            params={"strategy": body["key"], "execution_mode": "REPLAY"},
        ).json()
        assert data["data"]["decision"]["strategy_version"] == body["key"]
        stats = client.get(
            "/api/v1/signal-statistics",
            params={"strategy": body["key"], "execution_mode": "REPLAY"},
        ).json()["data"]
        assert stats["counts"]["total"] == 1
        with Session(engine) as s:
            assert s.scalar(select(func.count()).select_from(StrategyRevision)) == 1
            assert s.scalar(select(func.count()).select_from(SignalDecision)) == 4
        assert client.get("/api/v1/admin/audit").json()["meta"]["total"] == 2


def test_manual_retry_preserves_attempts_and_is_idempotent(workspace):
    app, engine, _ = workspace
    with Session(engine) as s, s.begin():
        job = Job(
            job_key="failed-management-test",
            kind="ANALYZE_CANDLE",
            status="FAILED",
            attempts=3,
            payload={},
        )
        s.add(job)
        s.flush()
        job_id = job.id
    with TestClient(app, base_url=ORIGIN) as client:
        headers = signed(client, ADMIN_EMAIL)
        result = client.post(f"/api/v1/admin/jobs/{job_id}/retry", headers=headers)
        assert (
            result.status_code == 200
            and result.json()["data"]["attempts"] == 3
            and result.json()["data"]["retry_limit"] == 6
        )
        assert client.post(f"/api/v1/admin/jobs/{job_id}/retry", headers=headers).status_code == 409
    claim = claim_job(engine, "ANALYZE_CANDLE", "retry-with-budget")
    assert claim["attempts"] == 4
    assert finish_job(engine, claim["id"], claim["token"])
    with Session(engine) as s:
        assert s.get(Job, job_id).status == "SUCCESS"
        assert s.scalar(select(func.count()).select_from(AuditLog)) == 1


def test_statistics_separate_modes_filters_and_zero_denominators(auth_app, migrated_db):
    app, engine, _ = auth_app
    engine, ref = prepared(migrated_db, reference_end=recent_reference() - timedelta(minutes=30))
    assert process_one(engine, "stats")
    add_target(engine, ref)
    from app.decisions.evaluator import evaluate_one

    while evaluate_one(engine):
        pass
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/signal-statistics").status_code == 401
        signed(client)
        live = client.get("/api/v1/signal-statistics").json()["data"]
        assert live["counts"]["total"] == 0 and live["hit_rate"]["status"] == "N/A"
        replay = client.get(
            "/api/v1/signal-statistics", params={"execution_mode": "REPLAY"}
        ).json()["data"]
        assert (
            replay["counts"]["total"]
            == replay["counts"]["eligible"]
            == replay["counts"]["evaluated"]
            == 1
        )
        assert replay["coverage"]["numerator"] == 0 and replay["coverage"]["denominator"] == 1
        assert replay["hit_rate"]["value"] is None
        assert (
            client.get(
                "/api/v1/signal-statistics", params={"from": "2025-01-01T00:00:00"}
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/v1/signal-statistics", params={"execution_mode": "BACKTEST"}
            ).status_code
            == 422
        )


def test_admin_sync_job_uses_shared_recovery_without_blocking_loop(workspace, monkeypatch):
    app, engine, settings = workspace
    with TestClient(app, base_url=ORIGIN) as client:
        headers = signed(client, ADMIN_EMAIL)
        response = client.post(
            "/api/v1/admin/symbols/BTCUSDT/sync",
            json={"interval": "15m", "idempotency_key": "sync-worker-fixture"},
            headers=headers,
        )
        job_id = response.json()["data"]["id"]
    import app.management.runtime as runtime

    fake = FakeProvider()
    monkeypatch.setattr(runtime, "BinanceRest", lambda: fake)

    async def exercise():
        stop = asyncio.Event()
        task = asyncio.create_task(runtime.sync_loop(engine, settings, stop))
        try:
            for _ in range(200):
                await asyncio.sleep(0.05)
                with Session(engine) as s:
                    status = s.get(Job, job_id).status
                if status == "SUCCESS":
                    break
            assert status == "SUCCESS"
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)

    asyncio.run(exercise())
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(Candle)) == 1200


def test_late_live_is_visible_but_not_in_valid_metric_denominators(auth_app, migrated_db):
    app, engine, _ = auth_app
    engine, ref = prepared(
        migrated_db, origin="STREAM", reference_end=recent_reference() - timedelta(minutes=30)
    )
    assert process_one(engine, "late-stats")
    add_target(engine, ref)
    from app.decisions.evaluator import evaluate_one

    while evaluate_one(engine):
        pass
    with TestClient(app, base_url=ORIGIN) as client:
        signed(client)
        data = client.get("/api/v1/signal-statistics").json()["data"]
        assert data["counts"]["total"] == data["counts"]["late"] == 1
        assert data["counts"]["eligible"] == 0 and data["coverage"]["status"] == "N/A"


def test_admin_job_metadata_redacts_private_backtest_payload(workspace):
    app, engine, _ = workspace
    with Session(engine) as s, s.begin():
        job = Job(
            job_key="private-metadata-fixture",
            kind="BACKTEST",
            status="FAILED",
            attempts=3,
            payload={
                "owner_id": 999,
                "run_id": "DO_NOT_EXPOSE_PRIVATE_ID",
                "query": "DO_NOT_EXPOSE_CONTENT",
            },
        )
        s.add(job)
        s.flush()
        job_id = job.id
    with TestClient(app, base_url=ORIGIN) as client:
        headers = signed(client, ADMIN_EMAIL)
        response = client.get("/api/v1/admin/jobs", params={"kind": "BACKTEST"})
        assert "DO_NOT_EXPOSE" not in response.text and "owner_id" not in response.text
        row = response.json()["data"][0]
        assert row["context"] is None and row["can_retry"] is False
        assert client.post(f"/api/v1/admin/jobs/{job_id}/retry", headers=headers).status_code == 404
