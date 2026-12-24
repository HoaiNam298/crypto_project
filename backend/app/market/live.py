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
from app.market.ingestion import connection_state, process_event
from app.market.models import SyncState
from app.market.normalize import HISTORY_KEY
from app.market.provider import BinanceRest, ProviderError
from app.market.recovery import recover_once
from app.market.storage import save_state
from app.market.sync import sync_symbols, sync_tickers

logger = logging.getLogger("crypto.ingest")
WS_URL = "wss://fstream.binance.com/market/ws/btcusdt@kline_15m"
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


async def repair_loop(engine, settings, stop, ready):
    while not stop.is_set():
        await wait(stop, settings.recovery_interval_seconds)
        if ready.is_set() and not stop.is_set():
            try:
                result = await io(recover_once, engine, BinanceRest(), settings, periodic=True)
                logger.info(
                    "history_verified missing=%s inserted=%s",
                    result.get("missing"),
                    result.get("inserted"),
                )
            except (ProviderError, ValueError, KeyError, TypeError, OverflowError):
                await io(
                    save_state, engine, HISTORY_KEY, status="ERROR", error_code="RECOVERY_FAILED"
                )
                logger.warning("history_recovery_failed")


async def stream_loop(engine, settings, stop, ready):
    failures = 0
    loop = asyncio.get_running_loop()
    while not stop.is_set():
        await io(connection_state, engine, "CONNECTING")
        try:
            async with connect(
                WS_URL,
                open_timeout=10,
                close_timeout=3,
                ping_interval=20,
                ping_timeout=20,
                max_queue=1024,
            ) as websocket:
                await io(connection_state, engine, "BACKFILLING", connected=True)
                result = await io(recover_once, engine, BinanceRest(), settings)
                logger.info(
                    "history_recovered missing=%s inserted=%s",
                    result.get("missing"),
                    result.get("inserted"),
                )
                await io(connection_state, engine, "CONNECTED")
                ready.set()
                last_valid, last_flush, last_warning = loop.time(), 0, 0
                while not stop.is_set():
                    if loop.time() - last_valid > settings.source_stale_seconds:
                        raise TimeoutError("SOURCE_SILENT")
                    try:
                        message = await asyncio.wait_for(websocket.recv(), timeout=2)
                    except TimeoutError:
                        continue
                    try:
                        event = json.loads(message)
                        closed = event["k"]["x"]
                        if (
                            closed is False
                            and loop.time() - last_flush < settings.preview_flush_seconds
                        ):
                            continue
                        result = await io(process_event, engine, event, settings)
                        last_flush, last_valid, failures = loop.time(), loop.time(), 0
                        if result["closed"]:
                            logger.info("closed_candle_saved inserted=%s", result["inserted"])
                    except (ValueError, KeyError, TypeError, OverflowError):
                        if loop.time() - last_warning >= 5:
                            logger.warning("source_event_rejected")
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
            logger.warning("source_disconnected attempt=%s", failures)
        finally:
            ready.clear()
            await io(
                connection_state,
                engine,
                "DISCONNECTED",
                error_code=None if stop.is_set() else "SOURCE_DISCONNECTED",
            )
        await wait(stop, min(30, 2 ** min(failures, 4)) + random.random())


async def run_pipeline(engine, settings, stop, leader, heartbeat):
    backend_pid = leader.scalar(text("SELECT pg_backend_pid()"))

    async def pulse():
        while not stop.is_set():
            # One small query on the dedicated lock connection; never silently reacquire after loss.
            if leader.scalar(text("SELECT pg_backend_pid()")) != backend_pid:
                raise RuntimeError("LEADERSHIP_LOST")
            heartbeat(engine)
            await wait(stop, settings.worker_interval_seconds)

    async def analysis_loop():
        while not stop.is_set():
            worked = await io(process_one, engine, f"market-worker:{backend_pid}")
            if not worked:
                await wait(stop, 1)
            else:
                await asyncio.sleep(0)

    async def evaluation_loop():
        while not stop.is_set():
            try:
                worked = await io(evaluate_one, engine)
            except (ValueError, KeyError, TypeError):
                logger.warning("evaluation_policy_or_input_error")
                worked = False
            await wait(stop, 0.05 if worked else 1)

    ready = asyncio.Event()
    tasks = [
        asyncio.create_task(coro)
        for coro in [
            pulse(),
            analysis_loop(),
            evaluation_loop(),
            market_loop(engine, settings, stop),
            repair_loop(engine, settings, stop, ready),
            stream_loop(engine, settings, stop, ready),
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
