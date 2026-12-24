from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from app.config import ROOT
from app.database import Job
from app.decisions.evaluator import evaluate_one
from app.decisions.models import AnalysisSnapshot, SignalDecision, SignalEvaluation
from app.decisions.service import process_one
from app.decisions.versions import seed_versions
from app.market.contexts import CONTEXTS, INTERVAL_MS, history_key, stream_key, websocket_url
from app.market.health import history_snapshot, source_health
from app.market.ingestion import connection_state, process_event
from app.market.models import (
    Candle,
    CandleCorrection,
    CurrentCandle,
    MarketSymbol,
    StreamConnection,
)
from app.market.normalize import normalize_candle, normalize_symbol, timestamp
from app.market.recovery import recover_once
from app.market.storage import store_candles
from app.market.sync import run_sync
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_auth import ORIGIN, login
from test_auth import auth_app as auth_app
from test_market import FakeProvider
from test_market import symbol as symbol_row


class ContextFeed(FakeProvider):
    """Explicit fake source, scoped gaps and interval-native closed candles."""

    def __init__(self):
        super().__init__()
        self.now = round(
            (
                datetime.now(UTC).replace(minute=17, second=0, microsecond=0) - timedelta(hours=2)
            ).timestamp()
            * 1000
        )
        self.context_gaps = set()

    def klines(self, symbol, interval, start_ms, end_ms, limit):
        step = INTERVAL_MS[interval]
        rows = []
        for ms in range(start_ms, end_ms + 1, step):
            if (symbol, interval, ms) in self.context_gaps:
                continue
            price = (10000 if symbol == "BTCUSDT" else 1000) + (ms // step) % 7
            rows.append(
                [
                    ms,
                    str(price),
                    str(price + 2),
                    str(price - 2),
                    str(price + 1),
                    "10",
                    ms + step - 1,
                    "100",
                ]
            )
            if len(rows) == limit:
                break
        return rows


def load_contexts(engine, settings, feed, bars=260):
    for symbol, interval in CONTEXTS:
        result = run_sync(engine, feed, settings, bars=bars, symbol=symbol, interval=interval)
        assert result["status"] == "COMPLETE"


@pytest.mark.parametrize("symbol,interval", CONTEXTS)
def test_interval_native_import_preview_close_and_idempotence(migrated_db, symbol, interval):
    settings, engine = migrated_db
    feed = ContextFeed()
    result = run_sync(engine, feed, settings, bars=7, page_size=2, symbol=symbol, interval=interval)
    assert result[history_key(symbol, interval)]["expected"] == 7
    step = INTERVAL_MS[interval]
    start = feed.now // step * step
    event = dict(
        e="kline",
        s=symbol,
        E=feed.now,
        st=1,
        k=dict(
            s=symbol,
            i=interval,
            t=start,
            T=start + step - 1,
            o="10",
            h="12",
            l="9",
            c="11",
            v="1",
            q="11",
            x=False,
            L=1,
        ),
    )
    assert process_event(engine, event, settings, received_at=timestamp(feed.now))["updated"]
    with Session(engine) as session:
        preview = session.scalar(select(CurrentCandle))
        assert preview.interval == interval
        assert preview.end_time - preview.open_time == timedelta(milliseconds=step)
        assert session.scalar(select(func.count()).select_from(Candle)) == 7
    event["E"] = start + step
    event["k"]["x"] = True
    for _ in range(3):
        process_event(engine, event, settings, received_at=timestamp(start + step + 1))
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Candle)) == 8
        assert session.scalar(select(func.count()).select_from(Job)) == 8
        assert session.scalar(select(func.count()).select_from(CurrentCandle)) == 0
        assert session.get(StreamConnection, stream_key(symbol, interval)).state == "CONNECTED"
    assert websocket_url(symbol, interval).endswith(f"/{symbol.lower()}@kline_{interval}")


def test_context_health_gaps_corrections_and_recovery_are_isolated(migrated_db):
    settings, engine = migrated_db
    feed = ContextFeed()
    load_contexts(engine, settings, feed, bars=5)
    step = INTERVAL_MS["1h"]
    missing = feed.now // step * step - 2 * step
    with Session(engine) as session, session.begin():
        eth = session.scalar(select(MarketSymbol.id).where(MarketSymbol.symbol == "ETHUSDT"))
        # A gap fixture before any analysis; preserve other contexts untouched.
        candle = session.scalar(
            select(Candle).where(
                Candle.symbol_id == eth,
                Candle.interval == "1h",
                Candle.open_time == timestamp(missing),
            )
        )
        session.execute(
            update(Job)
            .where(Job.job_key == f"analyze:candle:{candle.id}")
            .values(status="CANCELED")
        )
        session.delete(candle)
        btc = session.scalar(
            select(Candle)
            .join(MarketSymbol)
            .where(MarketSymbol.symbol == "BTCUSDT", Candle.interval == "15m")
            .limit(1)
        )
        session.add(
            CandleCorrection(
                candle_id=btc.id,
                original_hash=btc.source_hash,
                incoming_hash="f" * 64,
                incoming_values={"close": "99"},
                status="PENDING_REVIEW",
            )
        )
    for sym, tf in CONTEXTS:
        connection_state(
            engine,
            "CONNECTED",
            symbol=sym,
            interval=tf,
            connected=True,
            received_at=timestamp(feed.now),
            source_ms=feed.now,
        )
    with Session(engine) as session:
        statuses = {
            (s, i): source_health(session, settings, now=timestamp(feed.now), symbol=s, interval=i)
            for s, i in CONTEXTS
        }
        assert statuses[("ETHUSDT", "1h")]["missing_candles"] == 1
        assert statuses[("BTCUSDT", "15m")]["pending_corrections"] == 1
        assert statuses[("BTCUSDT", "1h")]["quality_status"] == "FRESH"
        assert statuses[("ETHUSDT", "15m")]["quality_status"] == "FRESH"
        assert statuses[("ETHUSDT", "15m")]["queued_analysis_jobs"] == 5
    # Remove a job only in the test fixture to model a pre-job import gap.
    from sqlalchemy import delete

    with Session(engine) as session, session.begin():
        session.execute(delete(Job).where(Job.status == "CANCELED"))
    recovered = recover_once(engine, feed, settings, symbol="ETHUSDT", interval="1h")
    assert recovered["missing"] == 0 and recovered["inserted"] == 1
    assert recover_once(engine, feed, settings, symbol="ETHUSDT", interval="1h")["inserted"] == 0
    with Session(engine) as session:
        assert (
            history_snapshot(session, feed.now, symbol="BTCUSDT", interval="15m")[
                "pending_corrections"
            ]
            == 1
        )


@pytest.mark.parametrize("symbol", ["BTCUSDT", "ETHUSDT"])
def test_snapshot_hourly_context_excludes_future_and_other_symbol(migrated_db, symbol):
    settings, engine = migrated_db
    feed = ContextFeed()
    load_contexts(engine, settings, feed)
    seed_versions(engine)
    with Session(engine) as session:
        symbol_id = session.scalar(select(MarketSymbol.id).where(MarketSymbol.symbol == symbol))
        reference = session.scalar(
            select(Candle)
            .where(Candle.symbol_id == symbol_id, Candle.interval == "15m")
            .order_by(Candle.open_time.desc())
        )
        ref_id, as_of = reference.id, reference.end_time
        hourly_end = feed.now // INTERVAL_MS["1h"] * INTERVAL_MS["1h"]
    raw = [
        hourly_end,
        "999999",
        "1000000",
        "999998",
        "999999",
        "10",
        hourly_end + INTERVAL_MS["1h"] - 1,
        "100",
    ]
    value = normalize_candle(raw, symbol_id, hourly_end + INTERVAL_MS["1h"], interval="1h")
    store_candles(engine, [value])
    with Session(engine) as session, session.begin():
        session.execute(
            update(Job).where(Job.job_key != f"analyze:candle:{ref_id}").values(status="CANCELED")
        )
    assert process_one(engine, "context-test")
    with Session(engine) as session:
        snapshot = session.scalar(select(AnalysisSnapshot))
        hourly = snapshot.result["hourly"]
        assert hourly["as_of"] == timestamp(hourly_end).isoformat()
        assert len(snapshot.inputs["hourly"]) == 250
        assert all(
            datetime.fromisoformat(r["end_time"]) <= as_of for r in snapshot.inputs["hourly"]
        )
        assert all(Decimal(r["close"]) < Decimal("999998") for r in snapshot.inputs["hourly"])
        ids = [r["candle_id"] for r in snapshot.inputs["hourly"]]
        assert set(session.scalars(select(Candle.symbol_id).where(Candle.id.in_(ids)))) == {
            symbol_id
        }


def test_four_contexts_have_independent_decisions_evaluations_and_api(auth_app, migrated_db):
    app, _, _ = auth_app
    settings, engine = migrated_db
    feed = ContextFeed()
    load_contexts(engine, settings, feed)
    seed_versions(engine)
    keep = []
    with Session(engine) as session, session.begin():
        for symbol, interval in CONTEXTS:
            refs = list(
                session.scalars(
                    select(Candle)
                    .join(MarketSymbol)
                    .where(MarketSymbol.symbol == symbol, Candle.interval == interval)
                    .order_by(Candle.open_time.desc())
                    .limit(2)
                )
            )
            keep.append(f"analyze:candle:{refs[1].id}")
        session.execute(update(Job).where(Job.job_key.not_in(keep)).values(status="CANCELED"))
    for _ in CONTEXTS:
        assert process_one(engine, "context-test")
    while evaluate_one(engine):
        pass
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(SignalDecision)) == 8
        assert (
            session.scalar(
                select(func.count())
                .select_from(SignalEvaluation)
                .where(SignalEvaluation.status == "EVALUATED")
            )
            == 8
        )
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200
        for symbol, interval in CONTEXTS:
            params = dict(symbol=symbol, interval=interval, execution_mode="REPLAY")
            payload = client.get(f"/api/v1/symbols/{symbol}/analysis", params=params)
            assert payload.status_code == 200
            body = payload.json()
            assert body["meta"]["symbol"] == symbol and body["meta"]["interval"] == interval
            assert body["data"]["decision"]["evaluation_status"] == "EVALUATED"
            history = client.get("/api/v1/signals", params=params).json()
            assert history["meta"]["total"] == 1
            candles = client.get(
                f"/api/v1/symbols/{symbol}/candles", params={"interval": interval, "limit": 3}
            ).json()
            assert len(candles["data"]) == 3


def test_eth_enable_migration_preserves_disabled_btc(migrated_db):
    _, engine = migrated_db
    config = Config(str(ROOT / "alembic.ini"))
    command.downgrade(config, "0007_session_auth")
    with Session(engine) as session, session.begin():
        for symbol in ("BTCUSDT", "ETHUSDT"):
            values = normalize_symbol(symbol_row(symbol), 1798070400000, {"COIN"}, set())
            values["supported"] = False
            session.add(MarketSymbol(**values))
    command.upgrade(config, "head")
    with Session(engine) as session:
        flags = dict(session.execute(select(MarketSymbol.symbol, MarketSymbol.supported)).all())
        assert flags == {"BTCUSDT": False, "ETHUSDT": True}


def test_scoped_consumers_do_not_drain_other_contexts(migrated_db):
    settings, engine = migrated_db
    feed = ContextFeed()
    load_contexts(engine, settings, feed, bars=5)
    seed_versions(engine)
    assert process_one(engine, "scoped-test", symbol="ETHUSDT", interval="1h")
    assert evaluate_one(engine, symbol="ETHUSDT", interval="1h")
    with Session(engine) as session:
        refs = list(
            session.execute(
                select(MarketSymbol.symbol, Candle.interval)
                .join(Candle, Candle.symbol_id == MarketSymbol.id)
                .join(SignalDecision, SignalDecision.reference_id == Candle.id)
            )
        )
        assert refs == [("ETHUSDT", "1h"), ("ETHUSDT", "1h")]
        assert (
            session.scalar(select(func.count()).select_from(Job).where(Job.status == "QUEUED"))
            == 19
        )
        assert session.scalar(select(func.count()).select_from(SignalEvaluation)) == 1
    assert not evaluate_one(engine, symbol="BTCUSDT", interval="1h")
