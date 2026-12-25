import asyncio
import logging
import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from sqlalchemy.exc import SQLAlchemyError

from app.backtests.compute import calculate_batch
from app.backtests.service import commit_batch, prepare_batch
from app.decisions.service import LeaseLost
from app.jobs import claim_job, finish_job
from app.market.live import io, wait

logger = logging.getLogger("crypto.backtest")


async def run_loop(engine, settings, stop):
    """One bounded CPU process; market I/O remains on the existing asyncio worker."""
    while not stop.is_set():
        claim = None
        try:
            claim = await io(claim_job, engine, "BACKTEST", "backtest-worker")
            if claim is None:
                await wait(stop, 1)
                continue
            started = time.monotonic()
            logger.info("backtest_started job_id=%s attempt=%s", claim["id"], claim["attempts"])
            with ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn")
            ) as pool:
                while not stop.is_set():
                    if time.monotonic() - started > settings.backtest_timeout_seconds:
                        raise TimeoutError()
                    batch = await io(prepare_batch, engine, claim)
                    work = asyncio.get_running_loop().run_in_executor(
                        pool,
                        calculate_batch,
                        batch["primary"],
                        batch["hourly"],
                        batch["times"],
                        batch["interval"],
                        batch["delta"],
                    )
                    try:
                        samples = await asyncio.shield(work)
                    except asyncio.CancelledError:
                        # Drain the bounded batch before releasing leadership.
                        await work
                        raise
                    if stop.is_set():
                        break
                    complete = await io(commit_batch, engine, claim, batch["offset"], samples)
                    if complete:
                        logger.info("backtest_completed job_id=%s", claim["id"])
                        break
                    await asyncio.sleep(0)
        except LeaseLost:
            logger.info("backtest_lease_lost_or_canceled")
        except (ValueError, KeyError, TypeError):
            if claim:
                await io(
                    finish_job,
                    engine,
                    claim["id"],
                    claim["token"],
                    error_code="BACKTEST_INPUT_OR_VERSION_ERROR",
                    max_attempts=1,
                )
            logger.warning("backtest_input_or_version_error")
        except (TimeoutError, BrokenProcessPool):
            if claim:
                await io(
                    finish_job,
                    engine,
                    claim["id"],
                    claim["token"],
                    error_code="BACKTEST_RESOURCE_LIMIT",
                )
            logger.warning("backtest_resource_limit")
        except SQLAlchemyError:
            logger.warning("backtest_database_unavailable")
            await wait(stop, 2)
        except Exception:
            # A failed CPU task must not terminate the independent market pipeline.
            logger.warning("backtest_compute_failed")
            if claim:
                try:
                    await io(
                        finish_job,
                        engine,
                        claim["id"],
                        claim["token"],
                        error_code="BACKTEST_COMPUTE_FAILED",
                    )
                except SQLAlchemyError:
                    logger.warning("backtest_failure_save_unavailable")
            await wait(stop, 1)
