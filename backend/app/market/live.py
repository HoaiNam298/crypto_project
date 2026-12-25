import asyncio
import json
import logging
import random
import signal
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from app.decisions.evaluator import evaluate_one
from app.decisions.service import process_one
from app.management.controls import enabled
from app.market.contexts import CONTEXTS, history_key, websocket_url
from app.market.ingestion import connection_state, process_event
from app.market.models import SyncState
from app.market.normalize import HISTORY_INTERVAL, HISTORY_SYMBOL
from app.market.provider import BinanceRest, ProviderError
from app.market.recovery import recover_once
from app.market.storage import save_state
from app.market.sync import sync_symbols, sync_tickers

logger = logging.getLogger("crypto.ingest")
LEADER_KEY = 60615001


@contextmanager
def leadership(engine):
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        acquired = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LEADER_KEY})
        try:
            yield connection if acquired else None
        finally:
            if acquired and not connection.invalidated:
                try:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LEADER_KEY})
                except SQLAlchemyError:
                    pass


async def io(function, *args, **kwargs):
    """Finish the bounded I/O operation before releasing leadership on cancellation."""
    operation = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(operation)
    except asyncio.CancelledError:
        await operation
        raise


async def wait(stop, seconds):
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


def refresh_market(engine, provider, settings):
    source_ms = provider.server_time()
    with Session(engine) as session:
        state = session.get(SyncState, "symbols")
        needs_catalog = (
            not state
            or not state.source_as_of
            or (datetime.now(UTC) - state.source_as_of).total_seconds() > 3600
            or state.status != "COMPLETE"
        )
    if needs_catalog:
        sync_symbols(engine, provider, source_ms, settings)
    return sync_tickers(engine, provider, source_ms)


async def market_loop(engine, settings, stop):
    provider = BinanceRest()
    while not stop.is_set():
        try:
            await io(refresh_market, engine, provider, settings)
        except (ProviderError, ValueError, KeyError, TypeError, OverflowError):
            await io(
                save_state, engine, "tickers", status="ERROR", error_code="MARKET_REFRESH_FAILED"
            )
            logger.warning("market_refresh_failed")
        await wait(stop, settings.market_refresh_seconds)


async def repair_loop(
    engine, settings, stop, ready, symbol=HISTORY_SYMBOL, interval=HISTORY_INTERVAL
):
    while not stop.is_set():
        await wait(stop, settings.recovery_interval_seconds)
        if ready.is_set() and not stop.is_set() and await io(enabled, engine, symbol):
            try:
                result = await io(
                    recover_once,
                    engine,
                    BinanceRest(),
                    settings,
                    periodic=True,
                    symbol=symbol,
                    interval=interval,
                )
                logger.info(
                    "history_verified symbol=%s interval=%s missing=%s inserted=%s",
                    symbol,
                    interval,
                    result.get("missing"),
                    result.get("inserted"),
                )
            except (ProviderError, ValueError, KeyError, TypeError, OverflowError):
                await io(
                    save_state,
                    engine,
                    history_key(symbol, interval),
                    status="ERROR",
                    error_code="RECOVERY_FAILED",
                )
                logger.warning("history_recovery_failed symbol=%s interval=%s", symbol, interval)


async def stream_loop(
    engine, settings, stop, ready, symbol=HISTORY_SYMBOL, interval=HISTORY_INTERVAL
):
    failures = 0
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        if not await io(enabled, engine, symbol):
            await io(connection_state, engine, "PAUSED", symbol=symbol, interval=interval)
            await wait(stop, 3)
            continue
        await io(connection_state, engine, "CONNECTING", symbol=symbol, interval=interval)
        try:
            async with connect(
                websocket_url(symbol, interval),
                open_timeout=10,
                close_timeout=3,
                ping_interval=20,
                ping_timeout=20,
                max_queue=1024,
            ) as websocket:
                await io(
                    connection_state,
                    engine,
                    "BACKFILLING",
                    connected=True,
                    symbol=symbol,
                    interval=interval,
                )
                result = await io(
                    recover_once, engine, BinanceRest(), settings, symbol=symbol, interval=interval
                )
                logger.info(
                    "history_recovered symbol=%s interval=%s missing=%s inserted=%s",
                    symbol,
                    interval,
                    result.get("missing"),
                    result.get("inserted"),
                )
                await io(connection_state, engine, "CONNECTED", symbol=symbol, interval=interval)
                ready.set()
                last_valid, last_flush, last_warning = loop.time(), 0, 0
                while not stop.is_set():
                    if not await io(enabled, engine, symbol):
                        break
                    if loop.time() - last_valid > settings.source_stale_seconds:
                        raise TimeoutError("SOURCE_SILENT")
                    try:
                        message = await asyncio.wait_for(websocket.recv(), timeout=2)
                    except TimeoutError:
                        continue
                    try:
                        event = json.loads(message)
                        if event.get("s") != symbol or event.get("k", {}).get("i") != interval:
                            raise ValueError("STREAM_CONTEXT_MISMATCH")
                        closed = event["k"]["x"]
                        if (
                            closed is False
                            and loop.time() - last_flush < settings.preview_flush_seconds
                        ):
                            continue
                        result = await io(process_event, engine, event, settings)
                        last_flush, last_valid, failures = loop.time(), loop.time(), 0
                        if result["closed"]:
                            logger.info(
                                "closed_candle_saved symbol=%s interval=%s inserted=%s",
                                symbol,
                                interval,
                                result["inserted"],
                            )
                    except (ValueError, KeyError, TypeError, OverflowError):
                        if loop.time() - last_warning >= 5:
                            logger.warning(
                                "source_event_rejected symbol=%s interval=%s", symbol, interval
                            )
                            last_warning = loop.time()
        except asyncio.CancelledError:
            raise
        except (
            ConnectionClosed,
            InvalidHandshake,
            OSError,
            TimeoutError,
            ProviderError,
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
        ):
            failures += 1
            logger.warning(
                "source_disconnected symbol=%s interval=%s attempt=%s", symbol, interval, failures
            )
        finally:
            ready.clear()
            await io(
                connection_state,
                engine,
                "DISCONNECTED",
                error_code=None if stop.is_set() else "SOURCE_DISCONNECTED",
                symbol=symbol,
                interval=interval,
            )
        await wait(stop, min(30, 2 ** min(failures, 4)) + random.random())


async def run_pipeline(engine, settings, stop, leader, heartbeat):
    from app.backtests.runtime import run_loop
    from app.management.runtime import sync_loop

    backend_pid = leader.scalar(text("SELECT pg_backend_pid()"))

    async def pulse():
        while not stop.is_set():
            # One small query on the dedicated lock connection; never silently reacquire after loss.
            if leader.scalar(text("SELECT pg_backend_pid()")) != backend_pid:
                raise RuntimeError("LEADERSHIP_LOST")
            heartbeat(engine)
            await wait(stop, settings.worker_interval_seconds)

    bootstrap_done = asyncio.Event()

    async def analysis_loop(symbol, interval):
        await bootstrap_done.wait()
        while not stop.is_set():
            if not await io(enabled, engine, symbol):
                await wait(stop, 2)
                continue
            worked = await io(
                process_one,
                engine,
                f"market-worker:{backend_pid}:{symbol}:{interval}",
                symbol=symbol,
                interval=interval,
            )
            if not worked:
                await wait(stop, 1)
            else:
                await asyncio.sleep(0)

    async def evaluation_loop(symbol, interval):
        while not stop.is_set():
            try:
                worked = await io(evaluate_one, engine, symbol=symbol, interval=interval)
            except (ValueError, KeyError, TypeError):
                logger.warning("evaluation_policy_or_input_error")
                worked = False
            await wait(stop, 0.05 if worked else 1)

    async def sources_loop():
        for symbol, interval in CONTEXTS:
            if not await io(enabled, engine, symbol):
                continue
            try:
                await io(
                    recover_once, engine, BinanceRest(), settings, symbol=symbol, interval=interval
                )
            except (ProviderError, ValueError, KeyError, TypeError, OverflowError):
                await io(
                    save_state,
                    engine,
                    history_key(symbol, interval),
                    status="ERROR",
                    error_code="BOOTSTRAP_FAILED",
                )
                logger.warning("context_bootstrap_failed symbol=%s interval=%s", symbol, interval)
        bootstrap_done.set()
        streams = []
        for symbol, interval in CONTEXTS:
            ready = asyncio.Event()
            streams.extend(
                [
                    asyncio.create_task(
                        stream_loop(engine, settings, stop, ready, symbol, interval)
                    ),
                    asyncio.create_task(
                        repair_loop(engine, settings, stop, ready, symbol, interval)
                    ),
                ]
            )
        try:
            await asyncio.gather(*streams)
        finally:
            for task in streams:
                task.cancel()
            await asyncio.gather(*streams, return_exceptions=True)

    tasks = [
        asyncio.create_task(coro)
        for coro in [
            pulse(),
            run_loop(engine, settings, stop),
            sync_loop(engine, settings, stop),
            *[analysis_loop(symbol, interval) for symbol, interval in CONTEXTS],
            *[evaluation_loop(symbol, interval) for symbol, interval in CONTEXTS],
            market_loop(engine, settings, stop),
            sources_loop(),
        ]
    ]
    stopping = asyncio.create_task(stop.wait())
    try:
        done, _ = await asyncio.wait([*tasks, stopping], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in [*tasks, stopping]:
            task.cancel()
        await asyncio.gather(*tasks, stopping, return_exceptions=True)


async def supervise(engine, settings, heartbeat):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for event in [signal.SIGINT, signal.SIGTERM]:
        signal.signal(event, lambda *_: loop.call_soon_threadsafe(stop.set))
    while not stop.is_set():
        try:
            with leadership(engine) as leader:
                if leader is not None:
                    logger.info("ingest_leadership_acquired")
                    await run_pipeline(engine, settings, stop, leader, heartbeat)
                else:
                    logger.info("ingest_standby")
        except (SQLAlchemyError, RuntimeError):
            logger.warning("worker_database_or_leadership_lost")
        if not stop.is_set():
            await wait(stop, 5)
    return 0
