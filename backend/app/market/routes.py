from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.market.contexts import INTERVAL_MS, SYMBOLS, history_key
from app.market.health import source_health
from app.market.models import Candle, CurrentCandle, MarketSymbol, SyncState, TickerSnapshot
from app.market.normalize import HISTORY_INTERVAL, decimal_text

TICKER_STALE_SECONDS = 120  # Provisional display threshold; live refresh is implemented in T06.


def market_router(engine, settings):
    router = APIRouter(prefix="/api/v1", tags=["market"])

    def failure(request, code, message, status=422):
        return JSONResponse(
            status_code=status,
            content={
                "code": code,
                "message": message,
                "request_id": request.state.request_id,
            },
        )

    @router.get("/markets")
    def markets(
        request: Request,
        ranking: Literal["gainers", "losers", "volume"] = "volume",
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=10000),
    ):
        with Session(engine) as session:
            state = session.get(SyncState, "tickers")
            catalog = session.get(SyncState, "symbols")
            data = []
            if state and state.details.get("batch_id"):
                query = (
                    select(MarketSymbol, TickerSnapshot)
                    .join(TickerSnapshot)
                    .where(
                        TickerSnapshot.batch_id == UUID(state.details["batch_id"]),
                        MarketSymbol.eligible.is_(True),
                        MarketSymbol.status == "TRADING",
                        MarketSymbol.exchange == "BINANCE",
                        MarketSymbol.market == "USD_M_FUTURES",
                    )
                )
                if ranking == "gainers":
                    query = query.where(TickerSnapshot.change_pct > 0).order_by(
                        TickerSnapshot.change_pct.desc(), MarketSymbol.symbol
                    )
                elif ranking == "losers":
                    query = query.where(TickerSnapshot.change_pct < 0).order_by(
                        TickerSnapshot.change_pct, MarketSymbol.symbol
                    )
                else:
                    query = query.order_by(TickerSnapshot.quote_volume.desc(), MarketSymbol.symbol)
                for symbol, ticker in session.execute(query.offset(offset).limit(limit)):
                    data.append(
                        dict(
                            symbol=symbol.symbol,
                            last_price=decimal_text(ticker.last_price),
                            change_pct=decimal_text(ticker.change_pct),
                            quote_volume=decimal_text(ticker.quote_volume),
                            source_time=ticker.source_time.isoformat(),
                            quality_status="FRESH"
                            if 0
                            <= (datetime.now(UTC) - ticker.source_time).total_seconds()
                            <= TICKER_STALE_SECONDS
                            else "STALE",
                            window_open_time=ticker.window_open_time.isoformat(),
                            supported=symbol.supported,
                            supported_intervals=list(INTERVAL_MS)
                            if symbol.supported and symbol.symbol in SYMBOLS
                            else [],
                        )
                    )
            fresh = bool(
                state
                and state.source_as_of
                and state.status == "COMPLETE"
                and catalog
                and catalog.status == "COMPLETE"
                and 0
                <= (datetime.now(UTC) - state.source_as_of).total_seconds()
                <= TICKER_STALE_SECONDS
            )
            if not fresh:
                for row in data:
                    row["quality_status"] = "STALE"
            fresh = fresh and all(row["quality_status"] == "FRESH" for row in data)
            return dict(
                data=data,
                meta=dict(
                    as_of=state.source_as_of.isoformat() if state and state.source_as_of else None,
                    quality_status="INCOMPLETE" if not data else "FRESH" if fresh else "STALE",
                    exchange="BINANCE",
                    market="USD_M_FUTURES",
                    window="rolling_24h",
                    ranking=ranking,
                    limit=limit,
                    offset=offset,
                    reason="LATEST_STORED_SNAPSHOT" if data else "NO_STORED_RANKING_ROWS",
                ),
                request_id=request.state.request_id,
            )

    @router.get("/symbols/{symbol}/candles")
    def candles(
        request: Request,
        symbol: str,
        interval: str = HISTORY_INTERVAL,
        limit: int = Query(100, ge=1, le=1000),
        from_time: datetime | None = Query(None, alias="from"),
        to_time: datetime | None = Query(None, alias="to"),
        include_current: bool = True,
    ):
        if symbol not in SYMBOLS or interval not in INTERVAL_MS:
            return failure(
                request, "UNSUPPORTED_HISTORY", "Supported analysis: BTCUSDT/ETHUSDT, 15m/1h."
            )
        if any(value is not None and value.tzinfo is None for value in [from_time, to_time]):
            return failure(request, "TIMEZONE_REQUIRED", "Use a timestamp with UTC offset.")
        if from_time and to_time and from_time >= to_time:
            return failure(request, "INVALID_TIME_RANGE", "from must be before to (exclusive).")
        with Session(engine) as session:
            query = (
                select(Candle)
                .join(MarketSymbol)
                .where(
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                    MarketSymbol.symbol == symbol,
                    Candle.interval == interval,
                )
            )
            if from_time:
                query = query.where(Candle.open_time >= from_time)
            if to_time:
                query = query.where(Candle.open_time < to_time)
            rows = list(
                reversed(
                    session.scalars(query.order_by(Candle.open_time.desc()).limit(limit)).all()
                )
            )
            state = session.get(SyncState, history_key(symbol, interval))
            market = source_health(session, settings, symbol=symbol, interval=interval)
            data = [
                dict(
                    open_time=c.open_time.isoformat(),
                    end_time=c.end_time.isoformat(),
                    **{
                        key: decimal_text(getattr(c, key))
                        for key in ["open", "high", "low", "close", "volume", "quote_volume"]
                    },
                    closed=True,
                )
                for c in rows
            ]
            preview = (
                session.scalar(
                    select(CurrentCandle)
                    .join(MarketSymbol)
                    .where(
                        MarketSymbol.symbol == symbol,
                        MarketSymbol.exchange == "BINANCE",
                        MarketSymbol.market == "USD_M_FUTURES",
                        CurrentCandle.interval == interval,
                    )
                )
                if include_current
                else None
            )
            latest_closed = session.scalar(
                select(func.max(Candle.open_time))
                .join(MarketSymbol)
                .where(
                    MarketSymbol.symbol == symbol,
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                    Candle.interval == interval,
                )
            )
            preview_included = bool(
                preview
                and (latest_closed is None or preview.open_time > latest_closed)
                and (from_time is None or preview.open_time >= from_time)
                and (to_time is None or preview.open_time < to_time)
            )
            if preview_included:
                data.append(
                    dict(
                        open_time=preview.open_time.isoformat(),
                        end_time=preview.end_time.isoformat(),
                        **{
                            key: decimal_text(getattr(preview, key))
                            for key in ["open", "high", "low", "close", "volume", "quote_volume"]
                        },
                        closed=False,
                        source_event_time=preview.source_event_time.isoformat(),
                    )
                )
                data = sorted(data, key=lambda row: row["open_time"])[-limit:]
            return dict(
                data=data,
                meta=dict(
                    symbol=symbol,
                    interval=interval,
                    as_of=preview.source_event_time.isoformat()
                    if preview_included
                    else state.source_as_of.isoformat()
                    if state and state.source_as_of
                    else None,
                    quality_status=market["quality_status"],
                    collection_mode="CONTINUOUS"
                    if market["connection_state"] != "NOT_CONNECTED"
                    else "HISTORICAL_IMPORT",
                    preview_included=preview_included,
                    source=market,
                    limit=limit,
                    sync_status=state.status if state else "NOT_INITIALIZED",
                    continuity=state.details if state else None,
                ),
                request_id=request.state.request_id,
            )

    return router
