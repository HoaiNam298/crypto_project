import logging

from sqlalchemy.exc import SQLAlchemyError

from app.jobs import claim_job, finish_job
from app.management.controls import enabled
from app.market.live import io, wait
from app.market.provider import BinanceRest, ProviderError
from app.market.recovery import recover_once

logger = logging.getLogger("crypto.management")


async def sync_loop(engine, settings, stop):
    while not stop.is_set():
        claim = None
        try:
            claim = await io(claim_job, engine, "SYNC_CONTEXT", "context-sync", lease_seconds=600)
            if claim is None:
                await wait(stop, 2)
                continue
            payload = claim["payload"]
            if not await io(enabled, engine, payload["symbol"]):
                raise ValueError("ANALYSIS_DISABLED")
            await io(
                recover_once,
                engine,
                BinanceRest(),
                settings,
                symbol=payload["symbol"],
                interval=payload["interval"],
            )
            await io(finish_job, engine, claim["id"], claim["token"])
        except (ValueError, KeyError, TypeError, ProviderError):
            if claim:
                await io(
                    finish_job,
                    engine,
                    claim["id"],
                    claim["token"],
                    error_code="CONTEXT_SYNC_FAILED",
                )
            logger.warning("context_sync_failed")
        except SQLAlchemyError:
            logger.warning("context_sync_database_unavailable")
            await wait(stop, 3)
