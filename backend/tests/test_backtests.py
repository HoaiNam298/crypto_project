import asyncio
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from app.auth.service import AuthError
from app.backtests.compute import calculate_batch
from app.backtests.datasets import import_snapshot
from app.backtests.metrics import add_sample, empty_counters, report
from app.backtests.models import BacktestCandle, BacktestDataset, BacktestRun, BacktestSample
from app.backtests.routes import BacktestRequest
from app.backtests.runtime import run_loop
from app.backtests.service import commit_batch, create_run, prepare_batch
from app.database import Job
from app.decisions.service import LeaseLost, json_value
from app.experiments import DatasetPlan, load_plan, materialize
from app.jobs import claim_job, finish_job
from app.market.normalize import normalize_candle
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_auth import ADMIN_EMAIL, ORIGIN, login
from test_auth import auth_app as auth_app
from test_experiments import HistoricalFeed


@pytest.fixture
def registered(auth_app, tmp_path):
    app, engine, settings = auth_app
    config = load_plan().model_dump(mode="json")
    start = datetime(2025, 1, 1, tzinfo=UTC)
    for i, s in enumerate(config["splits"]):
        s.update(
            start=(start + timedelta(days=i)).isoformat(),
            end=(start + timedelta(days=i + 1)).isoformat(),
        )
    directory = tmp_path / "dataset"
    manifest = materialize(
        DatasetPlan.model_validate(config), directory, HistoricalFeed(), sleeper=lambda _: None
    )
    version = import_snapshot(engine, directory, expected=manifest)
    return app, engine, settings, version, directory, manifest


def body(version, key="backtest-fixture-0001", **patch):
    return BacktestRequest.model_validate(
        dict(
            dataset_version=version,
            idempotency_key=key,
            symbol="BTCUSDT",
            interval="15m",
            split="development",
            **patch,
        )
    )


def owner(engine):
    from app.auth.models import User

    with Session(engine) as s:
        return s.scalar(select(User.id).where(User.role == "USER"))


def batch(engine, claim):
    b = prepare_batch(engine, claim)
    samples = calculate_batch(b["primary"], b["hourly"], b["times"], b["interval"], b["delta"])
    return b, samples


def drain(engine, claim=None):
    claim = claim or claim_job(engine, "BACKTEST", "test-backtest")
    while True:
        b, samples = batch(engine, claim)
        if commit_batch(engine, claim, b["offset"], samples):
            break


def test_metrics_have_known_denominators_flat_abstain_and_invalid():
    counters = empty_counters()
    cases = [
        (True, "UP", "DOWN", "UP"),
        (True, "ABSTAIN", "UP", "UP"),
        (True, "DOWN", "DOWN", "FLAT"),
        (True, "UP", "ABSTAIN", None),
        (False, "ABSTAIN", "ABSTAIN", None),
    ]
    for eligible, trend, base, actual in cases:
        add_sample(
            counters,
            dict(
                analysis=dict(eligible=eligible),
                directions=dict(TREND_V1=trend, BASE_PREV_RETURN_V1=base),
                evaluation_status="EVALUATED" if actual else "INVALID",
                actual=actual,
                invalid_reasons=[] if actual else ["MISSING_TARGET"],
            ),
        )
    r = report(counters)
    assert (
        r["total_references"],
        r["eligible_count"],
        r["evaluated_count"],
        r["invalid_count"],
    ) == (5, 4, 3, 2)
    trend = r["strategies"]["TREND_V1"]
    assert trend["coverage"]["value"] == "0.75"
    assert trend["hit_rate"]["value"] == "0.5"
    assert trend["recall"]["UP"]["value"] == "0.5"  # Includes the ABSTAIN actual UP.
    assert trend["recall"]["DOWN"]["status"] == "N/A"
    assert trend["confusion"]["DOWN"]["FLAT"] == 1
    assert r["common_directed_intersection"]["evaluated_count"] == 2
    assert r["common_directed_intersection"]["hit_rate"]["BASE_PREV_RETURN_V1"]["value"] == "0"
    assert report(empty_counters())["strategies"]["TREND_V1"]["coverage"]["value"] is None


def test_snapshot_is_immutable_idempotent_and_tamper_rolls_back(registered):
    _, engine, _, version, directory, manifest = registered
    assert import_snapshot(engine, directory, expected=manifest) == version
    with Session(engine) as s:
        count = s.scalar(select(func.count()).select_from(BacktestCandle))
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(BacktestCandle).values(data={}))
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(BacktestDataset).values(manifest={}))
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(BacktestCandle)) == count
    # A different DB transaction cannot append a candle after publication.
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.add(
            BacktestCandle(
                dataset_version=version,
                symbol="BTCUSDT",
                interval="15m",
                end_time=datetime(2030, 1, 1, tzinfo=UTC),
                data={},
            )
        )
    manifest = copy.deepcopy(manifest)
    manifest["config"]["dataset_id"] = "OTHER"
    with pytest.raises(ValueError, match="UNAPPROVED"):
        import_snapshot(engine, directory, expected=manifest)


def test_api_owner_csrf_idempotency_quotas_and_holdout(registered):
    app, engine, settings, version, _, _ = registered
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/backtests").status_code == 401
        csrf = login(client).json()["data"]["csrf_token"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        request = body(version).model_dump(mode="json")
        assert client.post("/api/v1/backtests", json=request).status_code == 403
        assert client.get("/api/v1/backtest-datasets").json()["data"][0]["version"] == version
        first = client.post("/api/v1/backtests", json=request, headers=headers)
        assert first.status_code == 202
        run_id = first.json()["data"]["id"]
        assert (
            client.post("/api/v1/backtests", json=request, headers=headers).json()["data"]["id"]
            == run_id
        )
        assert (
            client.post(
                "/api/v1/backtests", json={**request, "interval": "1h"}, headers=headers
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/api/v1/backtests",
                json={**request, "idempotency_key": "backtest-second-0002"},
                headers=headers,
            ).status_code
            == 429
        )
        locked = client.post(
            "/api/v1/backtests", json={**request, "split": "final_test"}, headers=headers
        )
        assert locked.status_code == 409 and locked.json()["code"] == "FINAL_TEST_LOCKED"
        crossing = {**request, "end": "2025-01-03T00:00:00Z"}
        assert client.post("/api/v1/backtests", json=crossing, headers=headers).status_code == 422
        assert client.get(f"/api/v1/backtests/{run_id}").headers["cache-control"] == "no-store"
        assert client.get(f"/api/v1/backtests/{run_id}/samples").json()["data"] == []
        with TestClient(app, base_url=ORIGIN) as other:
            other_csrf = login(other, ADMIN_EMAIL).json()["data"]["csrf_token"]
            for path in (f"/api/v1/backtests/{run_id}", f"/api/v1/backtests/{run_id}/samples"):
                assert other.get(path).status_code == 404
            assert (
                other.post(
                    f"/api/v1/backtests/{run_id}/cancel",
                    headers={"Origin": ORIGIN, "X-CSRF-Token": other_csrf},
                ).status_code
                == 404
            )
            assert other.get("/api/v1/backtests").json()["meta"]["total"] == 0
        assert (
            client.post(f"/api/v1/backtests/{run_id}/cancel", headers=headers).json()["data"][
                "status"
            ]
            == "CANCELED"
        )
        assert client.post(f"/api/v1/backtests/{run_id}/cancel", headers=headers).status_code == 200
        settings.backtest_daily_user = 1
        assert (
            client.post(
                "/api/v1/backtests",
                json={**request, "idempotency_key": "backtest-third-0003"},
                headers=headers,
            ).status_code
            == 429
        )


def test_restart_resumes_without_duplicate_samples_or_statistics(registered):
    _, engine, settings, version, _, _ = registered
    run_id = create_run(engine, settings, owner(engine), body(version))
    first = claim_job(engine, "BACKTEST", "first")
    b, samples = batch(engine, first)
    assert not commit_batch(engine, first, 0, samples)
    with Session(engine) as s, s.begin():
        job = s.get(Job, first["id"])
        job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    second = claim_job(engine, "BACKTEST", "second")
    with pytest.raises(LeaseLost):
        commit_batch(engine, first, 0, samples)
    assert prepare_batch(engine, second)["offset"] == 32
    drain(engine, second)
    with Session(engine) as s:
        run = s.get(BacktestRun, run_id)
        result = run.report
        assert s.get(Job, run.job_id).error_code is None
        assert run.progress == 96 and result["total_references"] == 96
        assert result["evaluated_count"] == 96
        assert (
            s.scalar(
                select(func.count())
                .select_from(BacktestSample)
                .where(BacktestSample.run_id == run_id)
            )
            == 96
        )
        sample = s.scalar(select(BacktestSample).where(BacktestSample.run_id == run_id))
        assert datetime.fromisoformat(sample.payload["hourly"]["as_of"]) <= sample.as_of
    run2 = create_run(engine, settings, owner(engine), body(version, "backtest-repeat-0002"))
    drain(engine)
    with Session(engine) as s:
        assert s.get(BacktestRun, run2).report == result
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(BacktestSample).values(payload={}))
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(BacktestRun).where(BacktestRun.id == run_id).values(report={}))


def test_running_cancel_fences_uncommitted_batch(registered):
    app, engine, _, version, _, _ = registered
    with TestClient(app, base_url=ORIGIN) as client:
        csrf = login(client).json()["data"]["csrf_token"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        run_id = client.post(
            "/api/v1/backtests", json=body(version).model_dump(mode="json"), headers=headers
        ).json()["data"]["id"]
        claim = claim_job(engine, "BACKTEST", "cancel-test")
        b, samples = batch(engine, claim)
        commit_batch(engine, claim, b["offset"], samples)
        b, samples = batch(engine, claim)
        client.post(f"/api/v1/backtests/{run_id}/cancel", headers=headers)
        with pytest.raises(LeaseLost):
            commit_batch(engine, claim, b["offset"], samples)
        result = client.get(f"/api/v1/backtests/{run_id}").json()["data"]
        assert (
            result["status"] == "CANCELED" and result["progress"] == 32 and result["report"] is None
        )
        assert client.get(f"/api/v1/backtests/{run_id}/samples").json()["meta"]["total"] == 32


def test_spawn_worker_executes_job_without_blocking_async_loop(registered):
    _, engine, settings, version, _, _ = registered
    run_id = create_run(engine, settings, owner(engine), body(version))

    async def exercise():
        stop = asyncio.Event()
        task = asyncio.create_task(run_loop(engine, settings, stop))
        ticks = 0
        try:
            for _ in range(300):
                await asyncio.sleep(0.05)
                ticks += 1
                with Session(engine) as s:
                    run = s.get(BacktestRun, run_id)
                    status = s.get(Job, run.job_id).status
                if status == "SUCCESS":
                    break
                assert status in {"QUEUED", "RUNNING"}
            assert status == "SUCCESS" and ticks > 1
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)

    asyncio.run(exercise())


def test_failed_job_is_visible_and_has_bounded_attempts(registered):
    _, engine, settings, version, _, _ = registered
    run_id = create_run(engine, settings, owner(engine), body(version))
    for i in range(3):
        claim = claim_job(engine, "BACKTEST", "retry-test")
        assert claim["attempts"] == i + 1
        assert finish_job(
            engine, claim["id"], claim["token"], error_code="TEST_FAILURE", retry_delay=0
        )
    assert claim_job(engine, "BACKTEST", "retry-test") is None
    with Session(engine) as s:
        run = s.get(BacktestRun, run_id)
        assert s.get(Job, run.job_id).status == "FAILED" and run.progress == 0


def test_range_and_reference_limit_cannot_bypass_split_lock(registered):
    _, engine, settings, version, _, _ = registered
    uid = owner(engine)
    for patch in (
        dict(start="2025-01-01T00:01:00Z"),
        dict(start="2025-01-01T00:00:00"),
        dict(end="2025-01-03T00:00:00Z"),
    ):
        with pytest.raises(AuthError):
            create_run(engine, settings, uid, body(version, **patch))
    settings.backtest_max_references = 1
    with pytest.raises(AuthError, match="Reference count"):
        create_run(engine, settings, uid, body(version))


def test_future_target_and_hourly_data_do_not_change_reference_analysis():
    as_of = datetime(2025, 1, 1, 0, 15, tzinfo=UTC)
    feed = HistoricalFeed()

    def rows(interval, start, end):
        return [
            json_value(normalize_candle(r, 0, feed.server_time(), interval=interval))
            for r in feed.klines(
                "BTCUSDT",
                interval,
                int(start.timestamp() * 1000),
                int(end.timestamp() * 1000) - 1,
                499,
            )
        ]

    primary = rows("15m", as_of - timedelta(minutes=15 * 250), as_of + timedelta(minutes=15))
    hourly = rows(
        "1h",
        datetime(2025, 1, 1, tzinfo=UTC) - timedelta(hours=250),
        datetime(2025, 1, 1, 1, tzinfo=UTC),
    )
    before = calculate_batch(primary, hourly, [as_of], "15m", "0.001")[0]
    changed = copy.deepcopy(primary)
    for field in ("open", "high", "low", "close"):
        changed[-1][field] = "999999"
    changed[-1]["source_hash"] = "changed-target"
    future_hour = copy.deepcopy(hourly)
    for field in ("open", "high", "low", "close"):
        future_hour[-1][field] = "999999"
    future_hour[-1]["source_hash"] = "changed-future-hour"
    after = calculate_batch(changed, future_hour, [as_of], "15m", "0.001")[0]
    assert before["analysis"] == after["analysis"]
    assert before["hourly"] == after["hourly"]
    assert before["input_hash"] == after["input_hash"]
    assert before["actual"] == "FLAT" and after["actual"] == "UP"
    assert datetime.fromisoformat(after["hourly"]["as_of"]) <= as_of
    missing = calculate_batch(primary[:-1], hourly, [as_of], "15m", "0.001")[0]
    assert missing["evaluation_status"] == "INVALID" and missing["actual"] is None
    assert "MISSING_TARGET" in missing["invalid_reasons"]
    gap = calculate_batch(primary[:100] + primary[101:], hourly, [as_of], "15m", "0.001")[0]
    assert not gap["analysis"]["eligible"] and gap["evaluation_status"] == "INVALID"


def test_concurrent_idempotency_and_global_quotas(registered):
    _, engine, settings, version, _, _ = registered
    uid = owner(engine)

    def create(_):
        return create_run(engine, settings, uid, body(version))

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(create, range(2)))
    assert ids[0] == ids[1]
    settings.backtest_active_total = 1
    from app.auth.models import User

    with Session(engine) as s:
        admin = s.scalar(select(User.id).where(User.role == "ADMIN"))
    with pytest.raises(AuthError) as error:
        create_run(engine, settings, admin, body(version, "another-owner-0001"))
    assert error.value.status == 429
    with Session(engine) as s, s.begin():
        job = s.scalar(select(Job).where(Job.kind == "BACKTEST"))
        job.status = "CANCELED"
    settings.backtest_active_total = 4
    settings.backtest_daily_total = 1
    with pytest.raises(AuthError) as error:
        create_run(engine, settings, admin, body(version, "another-owner-0001"))
    assert error.value.status == 429


def test_import_hash_failure_rolls_back_entire_dataset(auth_app, tmp_path):
    _, engine, _ = auth_app
    from test_experiments import short_plan

    directory = tmp_path / "bad-snapshot"
    manifest = materialize(short_plan(), directory, HistoricalFeed(), sleeper=lambda _: None)
    path = directory / manifest["contexts"][-1]["file"]
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        import_snapshot(engine, directory, expected=manifest)
    with Session(engine) as s:
        assert s.scalar(select(func.count()).select_from(BacktestDataset)) == 0
        assert s.scalar(select(func.count()).select_from(BacktestCandle)) == 0


def test_unexpected_cpu_failure_does_not_stop_market_loop(registered, monkeypatch):
    _, engine, settings, version, _, _ = registered
    run_id = create_run(engine, settings, owner(engine), body(version))
    import app.backtests.runtime as runtime

    class FailedPool:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def submit(self, *_):
            raise RuntimeError("fixture CPU failure")

    monkeypatch.setattr(runtime, "ProcessPoolExecutor", lambda **_: FailedPool())

    def terminal(engine, job_id, token, **kwargs):
        return finish_job(engine, job_id, token, max_attempts=1, **kwargs)

    monkeypatch.setattr(runtime, "finish_job", terminal)

    async def exercise():
        stop = asyncio.Event()
        task = asyncio.create_task(run_loop(engine, settings, stop))
        try:
            for _ in range(100):
                await asyncio.sleep(0.05)
                with Session(engine) as s:
                    run = s.get(BacktestRun, run_id)
                    job = s.get(Job, run.job_id)
                    if job.status == "FAILED":
                        break
            assert job.status == "FAILED" and job.error_code == "BACKTEST_COMPUTE_FAILED"
            assert not task.done()
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)

    asyncio.run(exercise())
