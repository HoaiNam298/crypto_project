"""Predeclared holdout protocol. Never tune parameters or discard a poor result here."""

import hashlib
import json
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth.models import User
from app.auth.service import AuthError
from app.backtests.compute import calculate_batch
from app.backtests.metrics import add_sample, empty_counters
from app.backtests.metrics import report as metric_report
from app.backtests.models import (
    BacktestCandle,
    BacktestDataset,
    BacktestRun,
    BacktestSample,
    EvaluationRelease,
)
from app.backtests.service import current_versions, runner_version
from app.config import ROOT
from app.database import Job
from app.decisions.versions import digest
from app.experiments import DatasetPlan, context_bounds
from app.market.contexts import INTERVAL_MS
from app.market.normalize import normalize_candle

METHOD_FILES = (
    "backend/app/domain/analysis.py",
    "backend/app/domain/evaluation.py",
    "backend/app/backtests/compute.py",
    "backend/app/backtests/metrics.py",
    "backend/app/decisions/versions.py",
    "backend/app/experiments.py",
    "backend/app/market/normalize.py",
    "backend/app/market/contexts.py",
)
SUPPORT_FILES = (
    "backend/requirements.lock",
    "pyproject.toml",
    "alembic.ini",
    "backend/app/database.py",
    "backend/app/config.py",
    "backend/app/jobs.py",
    "backend/app/market/live.py",
    "backend/app/worker.py",
)


def hashes(paths):
    return {
        p: hashlib.sha256((ROOT / p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for p in paths
    }


def method_version():
    return digest(hashes(METHOD_FILES))


def frozen_code():
    return dict(
        runner=runner_version(),
        method_hash=method_version(),
        support=hashes(SUPPORT_FILES),
        source=hashes(
            sorted(
                str(p.relative_to(ROOT)).replace("\\", "/")
                for p in (ROOT / "backend").rglob("*.py")
                if "__pycache__" not in p.parts and "tests" not in p.parts
            )
        ),
    )


def evaluation_key(release_id, split, symbol, interval, *, repeat=False):
    return ("reproduce-" if repeat else "evaluate-") + digest([release_id, split, symbol, interval])


def audit_dataset(session, dataset):
    """Reconstruct the exact JSONL bytes from immutable DB rows before opening the holdout."""
    manifest = dataset.manifest
    plan = DatasetPlan.model_validate(manifest["config"])
    if (
        current_versions() != manifest["versions"]
        or digest(manifest["config"]) != manifest["config_digest"]
    ):
        raise ValueError("FREEZE_PROTOCOL_MISMATCH")
    checked = []
    for context in manifest["contexts"]:
        symbol, interval = context["symbol"], context["interval"]
        start, end = context_bounds(plan, interval)
        step = INTERVAL_MS[interval]
        previous = int(start.timestamp() * 1000) - step
        end_ms = int(end.timestamp() * 1000)
        hasher, count, gaps = hashlib.sha256(), 0, 0
        query = (
            select(BacktestCandle.data)
            .where(
                BacktestCandle.dataset_version == dataset.version,
                BacktestCandle.symbol == symbol,
                BacktestCandle.interval == interval,
            )
            .order_by(BacktestCandle.end_time)
        )
        for row in session.scalars(query.execution_options(yield_per=500)):
            t = int(datetime.fromisoformat(row["open_time"]).timestamp() * 1000)
            e = int(datetime.fromisoformat(row["end_time"]).timestamp() * 1000)
            if row["symbol"] != symbol or row["interval"] != interval or not previous < t < end_ms:
                raise ValueError("FREEZE_INPUT_IDENTITY_MISMATCH")
            raw = [
                t,
                *(row[k] for k in ("open", "high", "low", "close", "volume")),
                e - 1,
                row["quote_volume"],
            ]
            canonical = normalize_candle(raw, 0, end_ms, interval=interval)
            if (
                canonical is None
                or canonical["source_hash"] != row["source_hash"]
                or row["quality"] != "VALID"
            ):
                raise ValueError("FREEZE_INPUT_CONTENT_MISMATCH")
            hasher.update((json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode())
            count += 1
            gaps += (t - previous) // step - 1
            previous = t
        gaps += max(0, (end_ms - previous - step) // step)
        if (
            hasher.hexdigest() != context["sha256"]
            or count != context["candles"]
            or gaps != context["missing_candles"]
        ):
            raise ValueError("FREEZE_DATASET_CHECKSUM_MISMATCH")
        checked.append(
            dict(
                symbol=symbol,
                interval=interval,
                candles=count,
                missing=gaps,
                sha256=hasher.hexdigest(),
            )
        )
    if digest({c["file"]: c["sha256"] for c in manifest["contexts"]}) != dataset.version:
        raise ValueError("FREEZE_DATA_VERSION_MISMATCH")
    return checked


def freeze_release(engine, owner_id, dataset_version):
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(60615006)"))
        user = session.get(User, owner_id)
        if user is None or not user.is_active or user.role != "ADMIN":
            raise AuthError(
                403, "FORBIDDEN", "Only an active administrator can freeze an evaluation."
            )
        dataset = session.get(BacktestDataset, dataset_version)
        if dataset is None or not dataset.ready:
            raise AuthError(422, "DATASET_UNAVAILABLE", "Register the pinned dataset first.")
        existing = session.scalar(
            select(EvaluationRelease).where(EvaluationRelease.dataset_version == dataset_version)
        )
        if existing:
            if existing.owner_id != owner_id or existing.manifest["code"] != frozen_code():
                raise AuthError(
                    409,
                    "FROZEN_RELEASE_EXISTS",
                    "A different immutable freeze already exists for this holdout.",
                )
            return existing.id
        if session.scalar(
            select(BacktestRun.id)
            .where(
                BacktestRun.dataset_version == dataset_version,
                BacktestRun.config["split"].astext == "final_test",
            )
            .limit(1)
        ):
            raise AuthError(
                409, "HOLDOUT_ALREADY_USED", "This holdout cannot be declared untouched."
            )
        audit = audit_dataset(session, dataset)
        scopes = [
            dict(split=split, symbol=symbol, interval=interval)
            for split in ("validation", "final_test")
            for symbol in dataset.manifest["config"]["symbols"]
            for interval in dataset.manifest["config"]["intervals"]
        ]
        manifest = dict(
            protocol="INDEPENDENT_EVALUATION_V1",
            data_version=dataset_version,
            config_digest=dataset.manifest["config_digest"],
            config=dataset.manifest["config"],
            policy=dataset.manifest["policy"],
            versions=current_versions(),
            code=frozen_code(),
            input_audit=audit,
            scopes=scopes,
            reproduction=dict(split="final_test", symbol="BTCUSDT", interval="1h"),
            audit_points="FIRST_MIDDLE_LAST_OF_EACH_RUN_PREDECLARED",
            decisions="T07_PARAMETERS_UNCHANGED_NO_SELECTION_USING_FINAL_TEST",
            exposure="NO_PRIOR_FINAL_TEST_RUNS",
            mode="BACKTEST",
        )
        release_id = digest(manifest)
        session.add(
            EvaluationRelease(
                id=release_id, owner_id=owner_id, dataset_version=dataset_version, manifest=manifest
            )
        )
        return release_id


def validate_release(
    session,
    release_id,
    owner_id,
    dataset_version,
    split,
    symbol,
    interval,
    start,
    end,
    key,
    strategy,
):
    release = session.get(EvaluationRelease, release_id)
    if (
        release is None
        or release.owner_id != owner_id
        or release.dataset_version != dataset_version
    ):
        raise AuthError(404, "NOT_FOUND", "Evaluation freeze not found.")
    if release.manifest["code"] != frozen_code():
        raise AuthError(
            409, "FROZEN_CODE_MISMATCH", "Current code differs from the frozen evaluation."
        )
    scope = dict(split=split, symbol=symbol, interval=interval)
    plan = DatasetPlan.model_validate(release.manifest["config"])
    bounds = next(s for s in plan.splits if s.name == split)
    keys = {evaluation_key(release_id, split, symbol, interval)}
    if scope == release.manifest["reproduction"]:
        keys.add(evaluation_key(release_id, split, symbol, interval, repeat=True))
    if (
        scope not in release.manifest["scopes"]
        or start != bounds.start
        or end != bounds.end
        or key not in keys
        or strategy != "TREND_V1"
    ):
        raise AuthError(
            422,
            "FROZEN_SCOPE_REQUIRED",
            "Use the full predeclared scope and its deterministic request key.",
        )
    return release


def validate_run_release(session, run):
    config = run.config
    if not config.get("release_id"):
        if config["split"] == "final_test":
            raise ValueError("FINAL_TEST_LOCKED")
        return
    validate_release(
        session,
        config["release_id"],
        run.owner_id,
        run.dataset_version,
        config["split"],
        config["symbol"],
        config["interval"],
        datetime.fromisoformat(config["start"]),
        datetime.fromisoformat(config["end"]),
        run.idempotency_key,
        config["strategy"],
    )


def _audit_run(session, run, release):
    if (
        session.get(Job, run.job_id).status != "SUCCESS"
        or run.progress != run.config["total"]
        or run.report is None
    ):
        raise ValueError("EVALUATION_RUN_NOT_COMPLETE")
    validate_run_release(session, run)
    if run.created_at < release.created_at or run.provenance["evaluation_release"] != release.id:
        raise ValueError("RUN_PREDATES_FREEZE")
    counters = empty_counters()
    hasher = hashlib.sha256()
    start = datetime.fromisoformat(run.config["start"])
    step = timedelta(milliseconds=INTERVAL_MS[run.config["interval"]])
    query = (
        select(BacktestSample).where(BacktestSample.run_id == run.id).order_by(BacktestSample.as_of)
    )
    count = 0
    for sample in session.scalars(query.execution_options(yield_per=200)):
        p = sample.payload
        if sample.as_of != start + count * step or datetime.fromisoformat(
            p["target_at"]
        ) > datetime.fromisoformat(run.config["end"]):
            raise ValueError("EVALUATION_TIME_GRID_MISMATCH")
        if p["hourly"] and datetime.fromisoformat(p["hourly"]["as_of"]) > sample.as_of:
            raise ValueError("EVALUATION_FUTURE_CONTEXT")
        add_sample(counters, p)
        hasher.update((json.dumps(p, sort_keys=True, separators=(",", ":")) + "\n").encode())
        count += 1
    expected = dict(
        **metric_report(counters),
        config=run.config,
        provenance=run.provenance,
        result_digest=digest(dict(config=run.config, counters=counters)),
    )
    if count != run.progress or counters != run.counters or expected != run.report:
        raise ValueError("EVALUATION_METRIC_REAGGREGATION_MISMATCH")
    for offset in sorted({0, count // 2, count - 1}):
        as_of = start + offset * step

        def rows(interval, until):
            return list(
                session.scalars(
                    select(BacktestCandle.data)
                    .where(
                        BacktestCandle.dataset_version == run.dataset_version,
                        BacktestCandle.symbol == run.config["symbol"],
                        BacktestCandle.interval == interval,
                        BacktestCandle.end_time <= until,
                    )
                    .order_by(BacktestCandle.end_time.desc())
                    .limit(251)
                )
            )[::-1]

        calculated = calculate_batch(
            rows(run.config["interval"], as_of + step),
            rows("1h", as_of) if run.config["interval"] == "15m" else [],
            [as_of],
            run.config["interval"],
            release.manifest["versions"]["EVAL_V1"]["manifest"]["delta"],
        )[0]
        stored = session.get(BacktestSample, (run.id, as_of)).payload
        if stored != calculated:
            raise ValueError("EVALUATION_POINT_RECOMPUTATION_MISMATCH")
    return dict(
        count=count,
        sample_digest=hasher.hexdigest(),
        metric_reaggregation=True,
        domain_audit_points=sorted({0, count // 2, count - 1}),
    )


def publish_release(engine, owner_id, release_id):
    with Session(engine) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(60615006)"))
        release = session.get(EvaluationRelease, release_id)
        if release is None or release.owner_id != owner_id:
            raise AuthError(404, "NOT_FOUND", "Evaluation not found.")
        user = session.get(User, owner_id)
        if user is None or user.role != "ADMIN" or not user.is_active:
            raise AuthError(403, "FORBIDDEN", "Administrator required.")
        if release.report is not None:
            return release.report
        if release.manifest["code"] != frozen_code():
            raise ValueError("FROZEN_CODE_MISMATCH")
        results = []
        audits = {}
        runs = {}
        for scope in release.manifest["scopes"]:
            key = evaluation_key(release_id, **scope)
            run = session.scalar(
                select(BacktestRun).where(
                    BacktestRun.owner_id == owner_id, BacktestRun.idempotency_key == key
                )
            )
            if run is None:
                raise ValueError("EVALUATION_SCOPE_MISSING")
            audit = _audit_run(session, run, release)
            audits[key] = audit
            runs[key] = run
            results.append(
                dict(
                    **scope,
                    run_id=str(run.id),
                    start=run.config["start"],
                    end=run.config["end"],
                    metrics={
                        k: v for k, v in run.report.items() if k not in {"config", "provenance"}
                    },
                    audit=audit,
                )
            )
        scope = release.manifest["reproduction"]
        primary_key = evaluation_key(release_id, **scope)
        replica = session.scalar(
            select(BacktestRun).where(
                BacktestRun.owner_id == owner_id,
                BacktestRun.idempotency_key == evaluation_key(release_id, **scope, repeat=True),
            )
        )
        if replica is None:
            raise ValueError("REPRODUCTION_RUN_MISSING")
        reproduction = _audit_run(session, replica, release)
        if (
            replica.report != runs[primary_key].report
            or reproduction["sample_digest"] != audits[primary_key]["sample_digest"]
        ):
            raise ValueError("REPRODUCTION_MISMATCH")
        payload = dict(
            release_id=release_id,
            evidence_status="EVALUATED",
            execution_mode="BACKTEST",
            dataset_version=release.dataset_version,
            freeze_at=release.created_at.isoformat(),
            manifest=release.manifest,
            results=results,
            reproduction=dict(
                **reproduction,
                run_id=str(replica.id),
                primary_run_id=str(runs[primary_key].id),
                scope=scope,
                exact_report_match=True,
            ),
            limitations=[
                "Historical fixed holdout, not a LIVE validation or profit simulation.",
                "No fees, slippage, funding or position sizing are modeled.",
                "Hit rates are observed fractions, not calibrated future probabilities.",
                "Adjacent outcomes share information; no statistical significance claim.",
                "Development smoke is separate; only validation/test periods are included.",
                "Reusing this holdout after parameter changes is not a new independent test.",
            ],
        )
        payload["report_digest"] = digest(payload)
        release.report = payload
        release.published_at = session.scalar(select(func.clock_timestamp()))
        return payload


def context_evidence(session, symbol, interval, strategy):
    releases = session.scalars(
        select(EvaluationRelease)
        .where(EvaluationRelease.report.is_not(None))
        .order_by(EvaluationRelease.published_at.desc())
        .limit(20)
    )
    method = method_version()
    for release in releases:
        if release.manifest["code"]["method_hash"] != method:
            continue
        result = next(
            (
                r
                for r in release.report["results"]
                if r["split"] == "final_test"
                and r["symbol"] == symbol
                and r["interval"] == interval
            ),
            None,
        )
        if result and strategy in result["metrics"]["strategies"]:
            return dict(
                status="EVALUATED",
                report_ref=release.id,
                report_digest=release.report["report_digest"],
                published_at=release.published_at.isoformat(),
                start=result["start"],
                end=result["end"],
                execution_mode="BACKTEST",
                total_references=result["metrics"]["total_references"],
                invalid_count=result["metrics"]["invalid_count"],
                strategies=result["metrics"]["strategies"],
                common_directed_intersection=result["metrics"]["common_directed_intersection"],
            )
    return dict(status="EXPERIMENTAL", report_ref=None)
