from datetime import UTC, datetime

from sqlalchemy import func, select

from app.database import Job
from app.market.contexts import INTERVAL_MS, history_key, stream_key
from app.market.models import Candle, CandleCorrection, MarketSymbol, StreamConnection, SyncState
from app.market.normalize import (
    CLOCK_SKEW_SECONDS,
    HISTORY_INTERVAL,
    HISTORY_SYMBOL,
)
from app.market.storage import continuity


def history_snapshot(
    session, source_ms, *, grace_seconds=0, symbol=HISTORY_SYMBOL, interval=HISTORY_INTERVAL
):
    key = history_key(symbol, interval)
    step_ms = INTERVAL_MS[interval]
    symbol_id = session.scalar(
        select(MarketSymbol.id).where(
            MarketSymbol.symbol == symbol,
            MarketSymbol.exchange == "BINANCE",
            MarketSymbol.market == "USD_M_FUTURES",
        )
    )
    state = session.get(SyncState, key)
    scope = [Candle.symbol_id == symbol_id, Candle.interval == interval]
    first = session.scalar(select(func.min(Candle.open_time)).where(*scope))
    end_ms = (source_ms - grace_seconds * 1000) // step_ms * step_ms
    start_ms = round(first.timestamp() * 1000) if first else end_ms
    if state and state.details.get("start_ms") is not None:
        start_ms = min(start_ms, state.details["start_ms"])
    start_ms = min(start_ms, end_ms)
    opens = session.scalars(
        select(Candle.open_time).where(
            *scope,
            Candle.open_time >= datetime.fromtimestamp(start_ms / 1000, UTC),
            Candle.open_time < datetime.fromtimestamp(end_ms / 1000, UTC),
        )
    ).all()
    pending = session.scalar(
        select(func.count())
        .select_from(CandleCorrection)
        .join(Candle)
        .where(*scope, CandleCorrection.status == "PENDING_REVIEW")
    )
    latest = session.scalar(select(func.max(Candle.end_time)).where(*scope))
    result = continuity(
        [round(t.timestamp() * 1000) for t in opens], start_ms, end_ms, step_ms=step_ms
    )
    result.update(
        start_ms=start_ms,
        end_ms_exclusive=end_ms,
        pending_corrections=pending,
        initialized=first is not None,
        latest_closed_end=latest.isoformat() if latest else None,
    )
    return result


def source_health(session, settings, *, now=None, symbol=HISTORY_SYMBOL, interval=HISTORY_INTERVAL):
    now = now or datetime.now(UTC)
    history = history_snapshot(
        session,
        round(now.timestamp() * 1000),
        grace_seconds=settings.max_live_delay_seconds,
        symbol=symbol,
        interval=interval,
    )
    source = session.get(StreamConnection, stream_key(symbol, interval))
    symbol_record = session.scalar(
        select(MarketSymbol).where(
            MarketSymbol.symbol == symbol,
            MarketSymbol.exchange == "BINANCE",
            MarketSymbol.market == "USD_M_FUTURES",
        )
    )
    enabled = bool(symbol_record and symbol_record.supported and symbol_record.eligible)
    quality = "INCOMPLETE"
    if history["initialized"] and not history["missing"] and not history["pending_corrections"]:
        fresh = (
            enabled
            and source
            and source.state == "CONNECTED"
            and source.last_message_at
            and source.last_event_at
            and 0 <= (now - source.last_message_at).total_seconds() <= settings.source_stale_seconds
            and -CLOCK_SKEW_SECONDS
            <= (now - source.last_event_at).total_seconds()
            <= settings.source_stale_seconds
        )
        quality = "FRESH" if fresh else "STALE"
    return dict(
        enabled=enabled,
        quality_status=quality,
        connection_state=source.state if source else "NOT_CONNECTED",
        last_message_at=source.last_message_at.isoformat()
        if source and source.last_message_at
        else None,
        last_event_at=source.last_event_at.isoformat() if source and source.last_event_at else None,
        reconnect_count=source.reconnect_count if source else 0,
        error_code=source.error_code if source else None,
        latest_closed_end=history["latest_closed_end"],
        missing_candles=history["missing"],
        pending_corrections=history["pending_corrections"],
        queued_analysis_jobs=session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.kind == "ANALYZE_CANDLE",
                Job.status == "QUEUED",
                Job.payload["interval"].astext == interval,
                Job.payload["symbol_id"].astext
                == str(
                    session.scalar(
                        select(MarketSymbol.id).where(
                            MarketSymbol.symbol == symbol,
                            MarketSymbol.exchange == "BINANCE",
                            MarketSymbol.market == "USD_M_FUTURES",
                        )
                    )
                ),
            )
        ),
    )
