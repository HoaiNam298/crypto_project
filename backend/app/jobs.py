from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.database import Job


def enqueue_analysis(session, candle, origin, max_live_delay_seconds):
    now = session.scalar(select(func.clock_timestamp()))
    age = (now - candle.end_time).total_seconds()
    mode = "LIVE" if origin == "STREAM" and 0 <= age <= max_live_delay_seconds else "REPLAY"
    session.execute(
        insert(Job)
        .values(
            job_key=f"analyze:candle:{candle.id}",
            kind="ANALYZE_CANDLE",
            status="QUEUED",
            attempts=0,
            payload={
                "candle_id": candle.id,
                "symbol_id": candle.symbol_id,
                "interval": candle.interval,
                "reference_time": candle.end_time.isoformat(),
                "source_origin": origin,
                "execution_mode": mode,
                "live_eligible_until": (
                    candle.end_time + timedelta(seconds=max_live_delay_seconds)
                ).isoformat(),
            },
        )
        .on_conflict_do_nothing(index_elements=["job_key"])
    )


def claim_job(
    engine,
    kind,
    worker_id,
    *,
    lease_seconds=60,
    max_attempts=None,
    prioritize_stream=False,
    payload_scope=None,
):
    """Atomic claim/reclaim. Callers must implement a real handler before claiming."""
    with Session(engine) as session, session.begin():
        now = session.scalar(select(func.clock_timestamp()))
        limit = Job.retry_limit if max_attempts is None else max_attempts
        eligible = or_(Job.status == "QUEUED", (Job.status == "RUNNING") & (Job.lease_until <= now))
        scope = [
            Job.payload[key].astext == str(value) for key, value in (payload_scope or {}).items()
        ]
        session.execute(
            update(Job)
            .where(Job.kind == kind, eligible, Job.attempts >= limit, *scope)
            .values(
                status="FAILED",
                error_code="RETRY_LIMIT",
                lease_token=None,
                lease_until=None,
                claimed_by=None,
                updated_at=now,
            )
        )
        order = [Job.id.desc() if prioritize_stream else Job.id]
        if prioritize_stream:
            order.insert(0, (Job.payload["source_origin"].astext == "STREAM").desc().nullslast())
        job = session.scalar(
            select(Job)
            .where(
                Job.kind == kind,
                eligible,
                Job.attempts < limit,
                Job.available_at <= now,
                *scope,
            )
            .order_by(*order)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            return None
        if job.status == "RUNNING":
            job.error_code = "LEASE_EXPIRED"
        job.status, job.claimed_by = "RUNNING", worker_id
        job.attempts += 1
        job.lease_token = uuid4()
        job.lease_until = now + timedelta(seconds=lease_seconds)
        job.updated_at = now
        session.flush()
        return dict(
            id=job.id, token=job.lease_token, payload=dict(job.payload), attempts=job.attempts
        )


def finish_job(engine, job_id, token, *, error_code=None, max_attempts=None, retry_delay=5):
    """An expired worker cannot complete a job claimed again by another worker."""
    with Session(engine) as session, session.begin():
        now = session.scalar(select(func.clock_timestamp()))
        job = session.scalar(
            select(Job)
            .where(
                Job.id == job_id,
                Job.status == "RUNNING",
                Job.lease_token == token,
                Job.lease_until > now,
            )
            .with_for_update()
        )
        if job is None:
            return False
        job.status = (
            (
                "FAILED"
                if job.attempts >= (job.retry_limit if max_attempts is None else max_attempts)
                else "QUEUED"
            )
            if error_code
            else "SUCCESS"
        )
        job.error_code = error_code
        job.available_at = now + timedelta(seconds=retry_delay)
        job.lease_token = job.lease_until = job.claimed_by = None
        job.updated_at = now
        return True
