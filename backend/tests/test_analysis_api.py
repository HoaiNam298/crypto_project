from datetime import timedelta

from app.decisions.evaluator import evaluate_one
from app.decisions.models import AnalysisSnapshot, SignalDecision
from app.decisions.service import process_one
from app.market.models import Candle, CandleCorrection
from app.market.storage import store_candles
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_auth import ORIGIN, login
from test_auth import auth_app as auth_app
from test_decisions import prepared
from test_evaluation import add_target, recent_reference


def test_authentication_and_empty_analysis_contract(auth_app):
    app, _, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        for path in ("/api/v1/signals", "/api/v1/symbols/BTCUSDT/analysis"):
            assert client.get(path).status_code == 401
        assert login(client).status_code == 200
        analysis = client.get("/api/v1/symbols/BTCUSDT/analysis")
        assert analysis.status_code == 200 and analysis.json()["data"] is None
        assert analysis.json()["meta"]["as_of"] is None
        assert analysis.headers["cache-control"] == "no-store"
        history = client.get("/api/v1/signals").json()
        assert history["data"] == [] and history["meta"]["total"] == 0


def test_snapshot_history_and_evaluation_match_persisted_values(auth_app, migrated_db):
    app, _, _ = auth_app
    engine, reference_id = prepared(
        migrated_db, reference_end=recent_reference() - timedelta(minutes=30)
    )
    assert process_one(engine, "test-analysis")
    add_target(engine, reference_id)
    while evaluate_one(engine):
        pass
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200
        params = {"execution_mode": "REPLAY"}
        response = client.get("/api/v1/symbols/BTCUSDT/analysis", params=params)
        assert response.status_code == 200
        payload = response.json()
        with Session(engine) as session:
            decision = session.scalar(
                select(SignalDecision).where(SignalDecision.strategy_version == "TREND_V1")
            )
            snapshot = session.get(AnalysisSnapshot, decision.snapshot_id)
            data = payload["data"]
            assert data["snapshot"]["indicators"] == snapshot.result["primary"]["indicators"]
            assert isinstance(data["snapshot"]["indicators"]["ema20"], str)
            assert data["snapshot"]["input_hash"] == snapshot.input_hash
            assert data["decision"]["direction"] == decision.direction
            assert data["decision"]["evaluation"]["actual"] == "FLAT"
            assert data["decision"]["evaluation"]["correct"] is None  # TREND abstains here.
            assert payload["meta"]["as_of"] == decision.market_as_of.isoformat()
            assert payload["meta"]["snapshot_is_latest"] is False  # Target is already closed.
            assert (
                data["indicator_series"][-1]["indicators"]
                == snapshot.result["primary"]["indicators"]
            )
        history = client.get("/api/v1/signals", params=params).json()
        assert history["meta"]["total"] == 1 and len(history["data"]) == 1
        assert history["data"][0] == data["decision"]
        detail = client.get(
            "/api/v1/symbols/BTCUSDT/analysis",
            params={**params, "decision_id": data["decision"]["id"]},
        )
        assert detail.status_code == 200 and detail.json()["data"]["snapshot"] == data["snapshot"]
        assert (
            client.get(
                "/api/v1/symbols/BTCUSDT/analysis", params={"decision_id": data["decision"]["id"]}
            ).status_code
            == 404
        )
        boundary = data["decision"]["market_as_of"]
        assert client.get("/api/v1/signals", params={**params, "to": boundary}).json()["data"] == []
        assert (
            client.get("/api/v1/signals", params={**params, "from": boundary}).json()["meta"][
                "total"
            ]
            == 1
        )
        assert client.get("/api/v1/signals").json()["data"] == []


def test_modes_pagination_filters_and_later_correction_keep_snapshot(auth_app, migrated_db):
    app, _, _ = auth_app
    engine, reference_id = prepared(migrated_db)
    assert process_one(engine, "test-analysis")
    with Session(engine) as session:
        ref = session.get(Candle, reference_id)
        value = {
            key: getattr(ref, key)
            for key in (
                "symbol_id",
                "interval",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "quote_volume",
            )
        }
        value.update(
            open_time=ref.end_time,
            end_time=ref.end_time + timedelta(minutes=15),
            source_hash="e" * 64,
            quality="VALID",
        )
    store_candles(engine, [value], origin="STREAM")
    assert process_one(engine, "test-analysis")
    with Session(engine) as session, session.begin():
        ref = session.get(Candle, reference_id)
        session.add(
            CandleCorrection(
                candle_id=reference_id,
                incoming_hash="f" * 64,
                original_hash=ref.source_hash,
                incoming_values={"close": "999"},
                status="PENDING_REVIEW",
            )
        )
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200
        data = client.get(
            "/api/v1/symbols/BTCUSDT/analysis", params={"execution_mode": "REPLAY"}
        ).json()
        assert data["data"]["snapshot"]["eligible"] is True
        assert len(data["data"]["pending_input_corrections"]) == 1
        assert data["meta"]["quality_status"] == "INCOMPLETE"
        live = client.get("/api/v1/signals").json()
        replay = client.get("/api/v1/signals", params={"execution_mode": "REPLAY"}).json()
        assert live["data"][0]["execution_mode"] == "LIVE" and live["data"][0]["late"]
        assert {r["id"] for r in live["data"]}.isdisjoint(r["id"] for r in replay["data"])
        assert client.get("/api/v1/signals", params={"offset": 1}).json()["data"] == []
        assert (
            client.get("/api/v1/signals", params={"evaluation_status": "EVALUATED"}).json()["data"]
            == []
        )
        baseline = client.get("/api/v1/signals", params={"strategy": "BASE_PREV_RETURN_V1"}).json()
        assert baseline["data"][0]["strategy_version"] == "BASE_PREV_RETURN_V1"


def test_query_allowlist_and_time_boundaries(auth_app):
    app, _, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200
        for params in (
            {"symbol": "BNBUSDT"},
            {"interval": "3m"},
            {"strategy": "UNKNOWN"},
            {"execution_mode": "FAKE"},
            {"execution_mode": "BACKTEST"},
            {"limit": 101},
            {"offset": -1},
            {"direction": "FLAT"},
            {"from": "2026-01-01T00:00:00"},
            {"from": "2026-01-02T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
        ):
            response = client.get("/api/v1/signals", params=params)
            assert response.status_code == 422
            assert response.json()["request_id"] == response.headers["x-request-id"]
        assert client.get("/api/v1/symbols/BNBUSDT/analysis").status_code == 422
