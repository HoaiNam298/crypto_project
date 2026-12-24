from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.market.contexts import history_key, stream_key, validate_context
from app.market.health import history_snapshot
from app.market.models import Candle, CurrentCandle, MarketSymbol, StreamConnection, SyncState
from app.market.normalize import (
    HISTORY_INTERVAL,
    HISTORY_SYMBOL,
    normalize_candle,
    timestamp,
)
from app.market.storage import save_state, store_candles


def connection_state(
    engine,
    state,
    *,
    received_at=None,
    source_ms=None,
    error_code=None,
    connected=False,
    symbol=HISTORY_SYMBOL,
    interval=HISTORY_INTERVAL,
):
    with Session(engine) as session, session.begin():
        row = session.get(StreamConnection, stream_key(symbol, interval))
        if row is None:
            row = StreamConnection(
                stream_key=stream_key(symbol, interval), state=state, reconnect_count=0
            )
            session.add(row)
        row.state, row.error_code = state, error_code
        now = received_at or datetime.now(UTC)
        if connected:
            if row.last_connected_at:
                row.reconnect_count += 1
            row.last_connected_at = now
        if state == "DISCONNECTED":
            row.last_disconnected_at = now
        if received_at:
            row.last_message_at = max(row.last_message_at, now) if row.last_message_at else now
        if source_ms is not None:
            event_time = timestamp(source_ms)
            row.last_event_at = (
                max(row.last_event_at, event_time) if row.last_event_at else event_time
            )


def refresh_history_state(
    engine, source_ms, *, grace_seconds=0, symbol=HISTORY_SYMBOL, interval=HISTORY_INTERVAL
):
    key = history_key(symbol, interval)
    with Session(engine) as session:
        previous = session.get(SyncState, key)
        if previous and previous.source_as_of:
            source_ms = max(source_ms, round(previous.source_as_of.timestamp() * 1000))
        summary = history_snapshot(
            session, source_ms, grace_seconds=grace_seconds, symbol=symbol, interval=interval
        )
    status = "COMPLETE"
    if summary["pending_corrections"]:
        status = "CORRECTION_REQUIRED"
    elif not summary["initialized"] or summary["missing"]:
        status = "INCOMPLETE"
    save_state(
        engine,
        key,
        source_ms=source_ms,
        status=status,
        details=summary,
        watermark=timestamp(summary["watermark_ms"]) if summary["watermark_ms"] else None,
    )
    return dict(summary, status=status)


def store_preview(engine, values, event_ms, last_trade_id, received_at):
    with Session(engine) as session, session.begin():
        session.scalar(
            select(MarketSymbol.id).where(MarketSymbol.id == values["symbol_id"]).with_for_update()
        )
        latest = session.scalar(
            select(func.max(Candle.open_time)).where(
                Candle.symbol_id == values["symbol_id"],
                Candle.interval == values["interval"],
            )
        )
        if latest is not None and latest >= values["open_time"]:
            return False
        row = {k: v for k, v in values.items() if k not in {"source_hash", "quality"}}
        row.update(
            source_event_time=timestamp(event_ms),
            last_trade_id=last_trade_id,
            received_at=received_at,
        )
        statement = insert(CurrentCandle).values(**row)
        newer = (CurrentCandle.open_time < values["open_time"]) | (
            (CurrentCandle.open_time == values["open_time"])
            & (
                (CurrentCandle.source_event_time < timestamp(event_ms))
                | (
                    (CurrentCandle.source_event_time == timestamp(event_ms))
                    & (CurrentCandle.last_trade_id < last_trade_id)
                )
            )
        )
        result = session.execute(
            statement.on_conflict_do_update(
                index_elements=["symbol_id", "interval"],
                set_={
                    key: getattr(statement.excluded, key)
                    for key in row
                    if key not in {"symbol_id", "interval"}
                },
                where=newer,
            ).returning(CurrentCandle.symbol_id)
        )
        return result.scalar_one_or_none() is not None


def process_event(engine, event, settings, *, received_at=None):
    received_at = received_at or datetime.now(UTC)
    kline = event["k"]
    symbol, interval = event.get("s"), kline.get("i")
    validate_context(symbol, interval)
    if (
        event.get("e") != "kline"
        or kline.get("s") != symbol
        or type(kline.get("x")) is not bool
        or event.get("st", 1) != 1
    ):
        raise ValueError("INVALID_EVENT_IDENTITY")
    event_ms, start, end = int(event["E"]), int(kline["t"]), int(kline["T"]) + 1
    if event_ms < start or event_ms > round(received_at.timestamp() * 1000) + 5000:
        raise ValueError("INVALID_EVENT_TIME")
    if kline["x"] and event_ms < end:
        raise ValueError("EARLY_FINAL_EVENT")
    with Session(engine) as session:
        symbol_id = session.scalar(
            select(MarketSymbol.id).where(
                MarketSymbol.symbol == symbol,
                MarketSymbol.market == "USD_M_FUTURES",
                MarketSymbol.exchange == "BINANCE",
                MarketSymbol.eligible.is_(True),
                MarketSymbol.supported.is_(True),
            )
        )
    if symbol_id is None:
        raise ValueError("SYMBOL_NOT_READY")
    raw = [start, kline["o"], kline["h"], kline["l"], kline["c"], kline["v"], end - 1, kline["q"]]
    values = normalize_candle(raw, symbol_id, max(event_ms, end), interval=interval)
    if kline["x"]:
        inserted = store_candles(
            engine,
            [values],
            origin="STREAM",
            max_live_delay_seconds=settings.max_live_delay_seconds,
        )
        refresh_history_state(engine, event_ms, symbol=symbol, interval=interval)
        result = dict(closed=True, inserted=inserted)
    else:
        result = dict(
            closed=False,
            updated=store_preview(engine, values, event_ms, int(kline["L"]), received_at),
        )
    connection_state(
        engine,
        "CONNECTED",
        received_at=received_at,
        source_ms=event_ms,
        symbol=symbol,
        interval=interval,
    )
    return result


def prune_previews(engine):
    with Session(engine) as session, session.begin():
        closed = (
            select(Candle.id)
            .where(
                Candle.symbol_id == CurrentCandle.symbol_id,
                Candle.interval == CurrentCandle.interval,
                Candle.open_time >= CurrentCandle.open_time,
            )
            .exists()
        )
        session.execute(delete(CurrentCandle).where(closed))
