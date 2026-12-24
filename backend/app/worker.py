import argparse
import asyncio
import logging
import signal
from threading import Event

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.database import WorkerHeartbeat, make_engine

logger = logging.getLogger("crypto.worker")


def heartbeat(engine):
    with engine.begin() as connection:
        connection.execute(
            insert(WorkerHeartbeat)
            .values(service="market-worker", last_seen_at=func.now())
            .on_conflict_do_update(index_elements=["service"], set_={"last_seen_at": func.now()})
        )


def heartbeat_is_fresh(engine):
    with engine.connect() as connection:
        age = connection.scalar(
            select(
                func.extract("epoch", func.clock_timestamp() - WorkerHeartbeat.last_seen_at)
            ).where(WorkerHeartbeat.service == "market-worker")
        )
    return age is not None and 0 <= age <= 30


def main():
    parser = argparse.ArgumentParser(
        description="Continuous market worker; --once is a heartbeat smoke test only."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--check", action="store_true", help="Exit 0 only for a fresh heartbeat.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = Settings()
    engine = make_engine(config)
    if args.check:
        try:
            return 0 if heartbeat_is_fresh(engine) else 1
        except SQLAlchemyError:
            return 1
        finally:
            engine.dispose()
    if not args.once:
        from app.market.live import supervise

        try:
            return asyncio.run(supervise(engine, config, heartbeat))
        finally:
            engine.dispose()
    stop = Event()
    for event in (signal.SIGINT, signal.SIGTERM):
        signal.signal(event, lambda *_: stop.set())
    try:
        while not stop.is_set():
            try:
                heartbeat(engine)
                logger.info("worker_heartbeat_saved")
            except SQLAlchemyError:
                logger.error("worker_database_unavailable")
                if args.once:
                    return 1
            if args.once:
                return 0
            stop.wait(config.worker_interval_seconds)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
