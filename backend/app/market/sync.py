import argparse
import json
import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import make_engine
from app.market.contexts import INTERVAL_MS, SYMBOLS, history_key
from app.market.models import Candle, CandleCorrection, MarketSymbol, TickerSnapshot
from app.market.normalize import (
    HISTORY_INTERVAL,
    HISTORY_SYMBOL,
    normalize_candle,
    normalize_symbol,
    normalize_ticker,
    timestamp,
)
from app.market.normalize import HISTORY_KEY as HISTORY_KEY
from app.market.provider import BinanceRest, ProviderError
from app.market.storage import chunks, continuity, save_state, store_candles

logger = logging.getLogger("crypto.market")


def sync_symbols(engine, provider, source_ms, settings):
    values, skipped = [], 0
    allowed = set(settings.market_underlying_types.split(","))
    excluded = set(settings.market_excluded_symbols.split(","))
    for raw in provider.exchange_info():
        try:
            values.append(normalize_symbol(raw, source_ms, allowed, excluded))
        except (KeyError, TypeError, ValueError, OverflowError):
            skipped += 1
    if not any(row["symbol"] == HISTORY_SYMBOL and row["eligible"] for row in values):
        raise ProviderError("REQUIRED_SYMBOL_UNAVAILABLE")
    with engine.begin() as connection:
        connection.execute(
            update(MarketSymbol)
            .where(MarketSymbol.exchange == "BINANCE", MarketSymbol.market == "USD_M_FUTURES")
            .values(eligible=False, status="NOT_IN_SOURCE")
        )
        for group in chunks(values):
            statement = insert(MarketSymbol).values(group)
            connection.execute(
                statement.on_conflict_do_update(
                    constraint="uq_market_symbol",
                    set_={
                        col: getattr(statement.excluded, col)
                        for col in group[0]
                        if col not in {"exchange", "market", "symbol", "supported"}
                    },
                )
            )
    details = {
        "symbols": len(values),
        "eligible": sum(v["eligible"] for v in values),
        "rejected": skipped,
    }
    save_state(engine, "symbols", source_ms=source_ms, details=details)
    if skipped:
        logger.warning("market_rows_rejected kind=symbol count=%s", skipped)
    return details


def sync_tickers(engine, provider, source_ms):
    with Session(engine) as session:
        symbols = dict(
            session.execute(
                select(MarketSymbol.symbol, MarketSymbol.id).where(
                    MarketSymbol.eligible.is_(True),
                    MarketSymbol.exchange == "BINANCE",
                    MarketSymbol.market == "USD_M_FUTURES",
                )
            ).all()
        )
    batch_id, values, rejected, seen = uuid4(), [], 0, set()
    raw_tickers = provider.tickers()
    if not isinstance(raw_tickers, list):
        raise ProviderError("INVALID_TICKER_RESPONSE")
    for raw in raw_tickers:
        symbol = raw.get("symbol") if isinstance(raw, dict) else None
        if symbol not in symbols:
            continue
        if symbol in seen:
            raise ValueError("DUPLICATE_TICKER_SYMBOL")
        seen.add(symbol)
        try:
            values.append(normalize_ticker(raw, symbols[symbol], batch_id))
        except (KeyError, TypeError, ValueError, OverflowError):
            rejected += 1
    if not values:
        raise ProviderError("NO_VALID_TICKERS")
    with engine.begin() as connection:
        for group in chunks(values):
            connection.execute(insert(TickerSnapshot).values(group))
    details = {
        "batch_id": str(batch_id),
        "tickers": len(values),
        "rejected": rejected,
        "missing_symbols": len(symbols.keys() - seen),
        "window": "rolling_24h",
    }
    save_state(engine, "tickers", source_ms=source_ms, details=details)
    if rejected:
        logger.warning("market_rows_rejected kind=ticker count=%s", rejected)
    return details


def sync_history(
    engine,
    provider,
    source_ms,
    bars,
    page_size,
    *,
    symbol=HISTORY_SYMBOL,
    interval=HISTORY_INTERVAL,
):
    key = history_key(symbol, interval)
    step_ms = INTERVAL_MS[interval]
    with Session(engine) as session:
        record = session.scalar(
            select(MarketSymbol).where(
                MarketSymbol.symbol == symbol,
                MarketSymbol.exchange == "BINANCE",
                MarketSymbol.market == "USD_M_FUTURES",
                MarketSymbol.eligible.is_(True),
                MarketSymbol.supported.is_(True),
            )
        )
        if record is None:
            raise ProviderError("HISTORY_SYMBOL_NOT_SUPPORTED")
        symbol_id = record.id
    end_ms = source_ms // step_ms * step_ms
    start_ms = end_ms - bars * step_ms
    cursor, inserted, pages, previews = start_ms, 0, 0, 0
    while cursor < end_ms:
        rows = provider.klines(symbol, interval, cursor, end_ms - 1, page_size)
        if not isinstance(rows, list):
            raise ProviderError("INVALID_KLINE_RESPONSE")
        if not rows:
            break
        pages += 1
        normalized = []
        for raw in rows:
            value = normalize_candle(raw, symbol_id, source_ms, interval=interval)
            if value is None:
                previews += 1
            elif timestamp(cursor) <= value["open_time"] < timestamp(end_ms):
                normalized.append(value)
        inserted += store_candles(engine, normalized)
        next_cursor = max(int(row[0]) for row in rows) + step_ms
        if next_cursor <= cursor:
            raise ProviderError("PAGINATION_NO_PROGRESS")
        cursor = next_cursor
    with Session(engine) as session:
        scope = [
            Candle.symbol_id == symbol_id,
            Candle.interval == interval,
            Candle.open_time >= timestamp(start_ms),
            Candle.open_time < timestamp(end_ms),
        ]
        opens = session.scalars(select(Candle.open_time).where(*scope)).all()
        pending = session.scalar(
            select(func.count())
            .select_from(CandleCorrection)
            .join(Candle)
            .where(*scope, CandleCorrection.status == "PENDING_REVIEW")
        )
    summary = continuity(
        [round(t.timestamp() * 1000) for t in opens], start_ms, end_ms, step_ms=step_ms
    )
    status = (
        "CORRECTION_REQUIRED" if pending else "INCOMPLETE" if summary["missing"] else "COMPLETE"
    )
    details = dict(
        summary,
        start_ms=start_ms,
        end_ms_exclusive=end_ms,
        inserted=inserted,
        pages=pages,
        previews_skipped=previews,
        pending_corrections=pending,
        mode="HISTORICAL_IMPORT",
    )
    save_state(
        engine,
        key,
        source_ms=source_ms,
        status=status,
        details=details,
        watermark=timestamp(summary["watermark_ms"]) if summary["watermark_ms"] else None,
    )
    return dict(details, status=status)


def run_sync(
    engine,
    provider,
    settings,
    *,
    bars=1200,
    page_size=499,
    symbol=HISTORY_SYMBOL,
    interval=HISTORY_INTERVAL,
):
    context_key = history_key(symbol, interval)
    results = {}
    try:
        source_ms = provider.server_time()
    except (ProviderError, ValueError, KeyError, TypeError) as error:
        code = str(error) if isinstance(error, ProviderError) else "INVALID_SERVER_TIME"
        for key in ["symbols", "tickers", context_key]:
            save_state(engine, key, status="ERROR", error_code=code)
        return {"status": "ERROR", "error_code": code}
    steps = [
        ("symbols", lambda: sync_symbols(engine, provider, source_ms, settings)),
        ("tickers", lambda: sync_tickers(engine, provider, source_ms)),
        (
            context_key,
            lambda: sync_history(
                engine, provider, source_ms, bars, page_size, symbol=symbol, interval=interval
            ),
        ),
    ]
    for key, action in steps:
        try:
            results[key] = action()
        except (ProviderError, ValueError, KeyError, TypeError, OverflowError) as error:
            code = str(error) if isinstance(error, ProviderError) else "INVALID_SOURCE_DATA"
            save_state(engine, key, status="ERROR", error_code=code)
            results[key] = {"status": "ERROR", "error_code": code}
            if key == "symbols":
                for skipped_key in ["tickers", context_key]:
                    save_state(engine, skipped_key, status="ERROR", error_code="SYMBOL_SYNC_FAILED")
                break
    results["completed_at"] = datetime.now(UTC).isoformat()
    results["status"] = (
        "COMPLETE"
        if all(
            value.get("status", "COMPLETE") == "COMPLETE"
            for value in results.values()
            if isinstance(value, dict)
        )
        else "INCOMPLETE"
    )
    return results


def main():
    parser = argparse.ArgumentParser(
        description="One-shot public market import; no AI/trading calls."
    )
    parser.add_argument("--bars", type=int, default=1200)
    parser.add_argument("--page-size", type=int, default=499)
    parser.add_argument("--symbol", choices=SYMBOLS, default=HISTORY_SYMBOL)
    parser.add_argument("--interval", choices=INTERVAL_MS, default=HISTORY_INTERVAL)
    args = parser.parse_args()
    if not 1 <= args.bars <= 20000 or not 1 <= args.page_size <= 1500:
        parser.error("bars must be 1..20000 and page-size 1..1500")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings()
    engine = make_engine(settings)
    try:
        result = run_sync(
            engine,
            BinanceRest(),
            settings,
            bars=args.bars,
            page_size=args.page_size,
            symbol=args.symbol,
            interval=args.interval,
        )
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "COMPLETE" else 1
    except SQLAlchemyError:
        logger.error("market_sync_failed code=DATABASE_UNAVAILABLE_OR_SCHEMA_ERROR")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
