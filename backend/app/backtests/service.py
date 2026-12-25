import copy
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from app.auth.service import AuthError
from app.backtests.metrics import add_sample, empty_counters, report
from app.backtests.models import BacktestCandle, BacktestDataset, BacktestRun, BacktestSample
from app.database import Job
from app.decisions.service import _locked_job
from app.decisions.versions import digest, manifests
from app.experiments import DatasetPlan
from app.market.contexts import INTERVAL_MS

BATCH_SIZE = 32


def runner_version():
    root = Path(__file__).parent
    hashes = {
        p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for p in sorted(root.glob("*.py"))
    }
    return dict(digest=digest(hashes), files=hashes)


def current_versions():
    return {key: dict(kind=kind, manifest=value) for key, (kind, value) in manifests().items()}


def run_for_job(session, job):
    run = session.scalar(
        select(BacktestRun).where(BacktestRun.id == UUID(job.payload["run_id"])).with_for_update()
    )
    if (
        run is None
        or job.kind != "BACKTEST"
        or run.job_id != job.id
        or run.owner_id != job.payload["owner_id"]
        or run.dataset_version != run.config["dataset_version"]
    ):
        raise ValueError("BACKTEST_JOB_IDENTITY_MISMATCH")
    return run


def create_run(engine, settings, owner_id, body):
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(60615005)"))
        dataset = session.get(BacktestDataset, body.dataset_version)
        if dataset is None or not dataset.ready:
            raise AuthError(422, "DATASET_UNAVAILABLE", "Pinned dataset is not registered.")
        if body.split == "final_test" and not body.release_id:
            raise AuthError(409, "FINAL_TEST_LOCKED", "Final test remains locked until T16 freeze.")
        plan = DatasetPlan.model_validate(dataset.manifest["config"])
        split = next(s for s in plan.splits if s.name == body.split)
        start, end = body.start or split.start, body.end or split.end
        step_ms = INTERVAL_MS[body.interval]
        step = timedelta(milliseconds=step_ms)
        if any(
            t.utcoffset() != timedelta(0) or t.microsecond or int(t.timestamp() * 1000) % step_ms
            for t in (start, end)
        ) or not (split.start <= start < end <= split.end):
            raise AuthError(
                422, "INVALID_BACKTEST_RANGE", "Use aligned UTC boundaries within the chosen split."
            )
        total = int((end - start) / step)
        if total > settings.backtest_max_references:
            raise AuthError(
                422, "BACKTEST_TOO_LARGE", "Reference count exceeds this server's limit."
            )
        versions = current_versions()
        if versions != dataset.manifest["versions"]:
            raise AuthError(
                409, "DATASET_VERSION_MISMATCH", "Dataset protocol and analysis versions differ."
            )
        release = None
        if body.release_id:
            from app.backtests.releases import validate_release

            release = validate_release(
                session,
                body.release_id,
                owner_id,
                body.dataset_version,
                body.split,
                body.symbol,
                body.interval,
                start,
                end,
                body.idempotency_key,
                body.strategy,
            )
        config = dict(
            dataset_version=body.dataset_version,
            symbol=body.symbol,
            interval=body.interval,
            split=body.split,
            start=start.isoformat(),
            end=end.isoformat(),
            total=total,
            strategy=body.strategy,
            execution_mode="BACKTEST",
        )
        if release:
            config["release_id"] = release.id
        existing = session.scalar(
            select(BacktestRun).where(
                BacktestRun.owner_id == owner_id,
                BacktestRun.idempotency_key == body.idempotency_key,
            )
        )
        if existing:
            if existing.config != config:
                raise AuthError(
                    409, "IDEMPOTENCY_CONFLICT", "Key already belongs to a different request."
                )
            return existing.id
        now = session.scalar(select(func.clock_timestamp()))
        active = (
            select(BacktestRun.owner_id)
            .join(Job, Job.id == BacktestRun.job_id)
            .where(Job.status.in_(["QUEUED", "RUNNING"]))
        )
        recent = select(BacktestRun.owner_id).where(
            BacktestRun.created_at > now - timedelta(hours=24)
        )
        active_owners = list(session.scalars(active))
        recent_owners = list(session.scalars(recent))
        if (
            owner_id in active_owners
            or len(active_owners) >= settings.backtest_active_total
            or recent_owners.count(owner_id) >= settings.backtest_daily_user
            or len(recent_owners) >= settings.backtest_daily_total
        ):
            raise AuthError(
                429,
                "BACKTEST_QUOTA",
                "Backtest concurrency or rolling 24-hour quota reached.",
                headers={"Retry-After": "60"},
            )
        run_id = uuid4()
        job = Job(
            job_key=f"backtest:{run_id}",
            kind="BACKTEST",
            status="QUEUED",
            attempts=0,
            payload={"run_id": str(run_id), "owner_id": owner_id},
        )
        session.add(job)
        session.flush()
        session.add(
            BacktestRun(
                id=run_id,
                owner_id=owner_id,
                job_id=job.id,
                dataset_version=body.dataset_version,
                idempotency_key=body.idempotency_key,
                config=config,
                progress=0,
                counters=empty_counters(),
                provenance=dict(
                    data_version=dataset.version,
                    config_digest=dataset.manifest["config_digest"],
                    policy=dataset.manifest["policy"],
                    versions=versions,
                    versions_digest=digest(versions),
                    runner=runner_version(),
                    numeric_policy=versions["INDICATORS_V1"]["manifest"],
                    batch_size=BATCH_SIZE,
                    simulation_clock="HISTORICAL_CANDLE_END",
                    final_test_frozen=bool(release),
                    **(
                        dict(
                            evaluation_release=release.id, freeze_at=release.created_at.isoformat()
                        )
                        if release
                        else {}
                    ),
                ),
            )
        )
        return run_id


def prepare_batch(engine, claim):
    with Session(engine) as session, session.begin():
        job = _locked_job(session, claim)
        run = run_for_job(session, job)
        if (
            run.provenance["runner"] != runner_version()
            or run.provenance["versions"] != current_versions()
        ):
            raise ValueError("BACKTEST_VERSION_MISMATCH")
        config = run.config
        from app.backtests.releases import validate_run_release

        validate_run_release(session, run)
        count = min(BATCH_SIZE, config["total"] - run.progress)
        step = timedelta(milliseconds=INTERVAL_MS[config["interval"]])
        start = datetime.fromisoformat(config["start"]) + run.progress * step
        times = [start + i * step for i in range(count)]

        def rows(interval, until):
            return list(
                session.scalars(
                    select(BacktestCandle.data)
                    .where(
                        BacktestCandle.dataset_version == run.dataset_version,
                        BacktestCandle.symbol == config["symbol"],
                        BacktestCandle.interval == interval,
                        BacktestCandle.end_time <= until,
                    )
                    .order_by(BacktestCandle.end_time.desc())
                    .limit(250 + count + 1)
                )
            )[::-1]

        primary = rows(config["interval"], times[-1] + step)
        hourly = rows("1h", times[-1]) if config["interval"] == "15m" else []
        job.lease_until = session.scalar(select(func.clock_timestamp())) + timedelta(seconds=60)
        return dict(
            offset=run.progress,
            primary=primary,
            hourly=hourly,
            times=times,
            interval=config["interval"],
            delta=run.provenance["versions"]["EVAL_V1"]["manifest"]["delta"],
        )


def commit_batch(engine, claim, offset, samples):
    with Session(engine) as session, session.begin():
        job = _locked_job(session, claim)
        run = run_for_job(session, job)
        step = timedelta(milliseconds=INTERVAL_MS[run.config["interval"]])
        start = datetime.fromisoformat(run.config["start"]) + offset * step
        expected = [start + i * step for i in range(min(BATCH_SIZE, run.config["total"] - offset))]
        if (
            run.progress != offset
            or [datetime.fromisoformat(s["as_of"]) for s in samples] != expected
        ):
            raise ValueError("BACKTEST_PROGRESS_MISMATCH")
        counters = copy.deepcopy(run.counters)
        for sample in samples:
            add_sample(counters, sample)
        session.execute(
            insert(BacktestSample),
            [
                dict(run_id=run.id, as_of=datetime.fromisoformat(s["as_of"]), payload=s)
                for s in samples
            ],
        )
        run.progress += len(samples)
        run.counters = counters
        complete = run.progress == run.config["total"]
        if complete:
            run.report = dict(
                **report(counters),
                config=run.config,
                provenance=run.provenance,
                result_digest=digest(dict(config=run.config, counters=counters)),
            )
            job.status = "SUCCESS"
            job.error_code = None
            job.lease_until = job.lease_token = job.claimed_by = None
        else:
            job.lease_until = session.scalar(select(func.clock_timestamp())) + timedelta(seconds=60)
        job.updated_at = datetime.now(UTC)
        return complete
