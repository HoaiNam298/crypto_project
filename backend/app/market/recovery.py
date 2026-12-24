from sqlalchemy import select
from sqlalchemy.orm import Session

from app.market.contexts import INTERVAL_MS, history_key
from app.market.health import history_snapshot
from app.market.ingestion import prune_previews, refresh_history_state
from app.market.models import Candle, MarketSymbol
from app.market.normalize import HISTORY_INTERVAL, HISTORY_SYMBOL, normalize_candle
from app.market.provider import ProviderError
from app.market.storage import store_candles
from app.market.sync import sync_history, sync_symbols


def recover_once(
    engine, provider, settings, *, periodic=False, symbol=HISTORY_SYMBOL, interval=HISTORY_INTERVAL
):
    history_key(symbol, interval)
    step_ms = INTERVAL_MS[interval]
    source_ms = provider.server_time()
    # Give the live final event its configured window before REST claims a tail gap.
    check_ms = source_ms - settings.max_live_delay_seconds * 1000 if periodic else source_ms
    with Session(engine) as session:
        symbol_id = session.scalar(
            select(MarketSymbol.id).where(
                MarketSymbol.symbol == symbol,
                MarketSymbol.exchange == "BINANCE",
                MarketSymbol.market == "USD_M_FUTURES",
                MarketSymbol.eligible.is_(True),
                MarketSymbol.supported.is_(True),
            )
        )
    if symbol_id is None:
        sync_symbols(engine, provider, source_ms, settings)
        with Session(engine) as session:
            symbol_id = session.scalar(
                select(MarketSymbol.id).where(
                    MarketSymbol.symbol == symbol,
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                    MarketSymbol.eligible.is_(True),
                    MarketSymbol.supported.is_(True),
                )
            )
        if symbol_id is None:
            raise ProviderError("HISTORY_SYMBOL_NOT_SUPPORTED")
    with Session(engine) as session:
        summary = history_snapshot(session, check_ms, symbol=symbol, interval=interval)
    if not summary["initialized"]:
        return sync_history(
            engine, provider, source_ms, 1200, 499, symbol=symbol, interval=interval
        )
    ranges = [(gap["from_ms"], gap["to_ms_exclusive"]) for gap in summary["gaps"]]
    # Revalidate one canonical candle as overlap; preserve corrections and never overwrite.
    with Session(engine) as session:
        latest = session.scalar(
            select(Candle.open_time)
            .where(
                Candle.symbol_id == symbol_id,
                Candle.interval == interval,
            )
            .order_by(Candle.open_time.desc())
            .limit(1)
        )
    if latest:
        overlap = round(latest.timestamp() * 1000)
        ranges.append((overlap, overlap + step_ms))
    pages, inserted = 0, 0
    for start_ms, end_ms in ranges:
        cursor = start_ms
        while cursor < end_ms and pages < 10:
            rows = provider.klines(symbol, interval, cursor, end_ms - 1, 499)
            if not isinstance(rows, list):
                raise ProviderError("INVALID_KLINE_RESPONSE")
            if not rows:
                break
            values = [
                normalize_candle(row, symbol_id, source_ms, interval=interval)
                for row in rows
                if cursor <= int(row[0]) < end_ms
            ]
            inserted += store_candles(engine, [v for v in values if v], origin="BACKFILL")
            next_cursor = max(int(row[0]) for row in rows) + step_ms
            if next_cursor <= cursor:
                raise ProviderError("PAGINATION_NO_PROGRESS")
            cursor, pages = next_cursor, pages + 1
    prune_previews(engine)
    summary = refresh_history_state(
        engine,
        source_ms,
        grace_seconds=settings.max_live_delay_seconds if periodic else 0,
        symbol=symbol,
        interval=interval,
    )
    return dict(summary, pages=pages, inserted=inserted)
