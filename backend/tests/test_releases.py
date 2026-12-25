import copy
from datetime import datetime, timedelta

import pytest
from app.auth.models import User
from app.auth.service import AuthError
from app.backtests.models import BacktestRun, EvaluationRelease
from app.backtests.releases import context_evidence, evaluation_key, freeze_release, publish_release
from app.backtests.routes import BacktestRequest
from app.backtests.service import commit_batch, create_run
from app.jobs import claim_job
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_auth import ADMIN_EMAIL, ORIGIN, login
from test_auth import auth_app as auth_app
from test_backtests import batch, drain, owner
from test_backtests import registered as registered


def admin(engine):
    with Session(engine) as s:
        return s.scalar(select(User.id).where(User.role == "ADMIN"))


def request(
    version, release, split="validation", symbol="BTCUSDT", interval="15m", repeat=False, **patch
):
    return BacktestRequest.model_validate(
        dict(
            dataset_version=version,
            release_id=release,
            idempotency_key=evaluation_key(release, split, symbol, interval, repeat=repeat),
            split=split,
            symbol=symbol,
            interval=interval,
            **patch,
        )
    )


def complete(engine, settings, uid, version, release, scope, repeat=False):
    run_id = create_run(engine, settings, uid, request(version, release, **scope, repeat=repeat))
    drain(engine)
    return run_id


def test_freeze_privileges_full_scope_and_immutable_identity(registered):
    _, engine, settings, version, _, _ = registered
    with pytest.raises(AuthError):
        freeze_release(engine, owner(engine), version)
    uid = admin(engine)
    release = freeze_release(engine, uid, version)
    assert freeze_release(engine, uid, version) == release
    with Session(engine) as s:
        frozen = s.get(EvaluationRelease, release)
        assert frozen.manifest["exposure"] == "NO_PRIOR_FINAL_TEST_RUNS"
        assert len(frozen.manifest["scopes"]) == 8 and frozen.report is None
        assert context_evidence(s, "BTCUSDT", "15m", "TREND_V1")["status"] == "EXPERIMENTAL"
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(EvaluationRelease).values(manifest={}))
    with pytest.raises(AuthError):
        create_run(engine, settings, owner(engine), request(version, release, split="final_test"))
    with pytest.raises(AuthError) as error:
        create_run(
            engine,
            settings,
            uid,
            request(version, release, split="final_test", start="2025-01-03T00:15:00Z"),
        )
    assert error.value.code == "FROZEN_SCOPE_REQUIRED"
    bad = request(version, release, split="final_test").model_copy(
        update={"idempotency_key": "arbitrary-key-0001"}
    )
    with pytest.raises(AuthError):
        create_run(engine, settings, uid, bad)
    with pytest.raises(ValueError, match="SCOPE_MISSING"):
        publish_release(engine, uid, release)


def test_publish_requires_all_scopes_replica_and_passed_audit(registered, monkeypatch):
    app, engine, settings, version, _, _ = registered
    uid = admin(engine)
    release = freeze_release(engine, uid, version)
    with Session(engine) as s:
        manifest = s.get(EvaluationRelease, release).manifest
    run_ids = []
    for scope in manifest["scopes"]:
        run_ids.append(complete(engine, settings, uid, version, release, scope))
    with pytest.raises(ValueError, match="REPRODUCTION_RUN_MISSING"):
        publish_release(engine, uid, release)
    complete(engine, settings, uid, version, release, manifest["reproduction"], repeat=True)
    import app.backtests.releases as releases

    original = releases.metric_report
    with monkeypatch.context() as patch:

        def broken(counters):
            result = original(counters)
            result["eligible_count"] += 1
            return result

        patch.setattr(releases, "metric_report", broken)
        with pytest.raises(ValueError, match="REAGGREGATION_MISMATCH"):
            publish_release(engine, uid, release)
    report = publish_release(engine, uid, release)
    assert report["evidence_status"] == "EVALUATED" and len(report["results"]) == 8
    assert report["reproduction"]["exact_report_match"]
    assert publish_release(engine, uid, release) == report
    with Session(engine) as s:
        frozen = s.get(EvaluationRelease, release)
        for run_id in run_ids:
            run = s.get(BacktestRun, run_id)
            assert run.created_at >= frozen.created_at
            assert run.report["evidence_status"] == "EXPERIMENTAL"  # Preserve its original state.
        evidence = context_evidence(s, "BTCUSDT", "15m", "TREND_V1")
        assert evidence["status"] == "EVALUATED" and evidence["report_ref"] == release
    with pytest.raises(DBAPIError), Session(engine) as s, s.begin():
        s.execute(update(EvaluationRelease).values(report=None))
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client).status_code == 200
        assert client.get("/api/v1/evaluations/" + release).json()["data"]["report"] == report
        meta = client.get("/api/v1/symbols/BTCUSDT/analysis").json()["meta"]
        assert meta["evidence"]["status"] == "EVALUATED"
        assert client.get("/api/v1/backtests/" + str(run_ids[0])).status_code == 404


def test_changed_code_does_not_unlock_or_redeclare_holdout(registered, monkeypatch):
    _, engine, settings, version, _, _ = registered
    uid = admin(engine)
    release = freeze_release(engine, uid, version)
    import app.backtests.releases as releases

    code = copy.deepcopy(releases.frozen_code())
    code["method_hash"] = "changed"
    monkeypatch.setattr(releases, "frozen_code", lambda: code)
    with pytest.raises(AuthError) as error:
        create_run(engine, settings, uid, request(version, release, split="final_test"))
    assert error.value.code == "FROZEN_CODE_MISMATCH"
    with pytest.raises(AuthError):
        freeze_release(engine, uid, version)


def test_future_context_sample_prevents_publication(registered):
    _, engine, settings, version, _, _ = registered
    uid = admin(engine)
    release = freeze_release(engine, uid, version)
    create_run(engine, settings, uid, request(version, release))
    claim = claim_job(engine, "BACKTEST", "audit-fixture")
    while True:
        b, samples = batch(engine, claim)
        if b["offset"] == 0:
            samples[0]["hourly"]["as_of"] = (
                datetime.fromisoformat(samples[0]["as_of"]) + timedelta(hours=1)
            ).isoformat()
        if commit_batch(engine, claim, b["offset"], samples):
            break
    with pytest.raises(ValueError, match="FUTURE_CONTEXT"):
        publish_release(engine, uid, release)


def test_admin_api_csrf_and_unpublished_report_privacy(registered):
    app, engine, _, version, _, _ = registered
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/evaluations").status_code == 401
        csrf = login(client).json()["data"]["csrf_token"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        assert (
            client.post(
                "/api/v1/admin/evaluations/freeze",
                json={"dataset_version": version},
                headers=headers,
            ).status_code
            == 403
        )
        csrf = login(client, ADMIN_EMAIL).json()["data"]["csrf_token"]
        headers["X-CSRF-Token"] = csrf
        assert (
            client.post(
                "/api/v1/admin/evaluations/freeze", json={"dataset_version": version}
            ).status_code
            == 403
        )
        response = client.post(
            "/api/v1/admin/evaluations/freeze", json={"dataset_version": version}, headers=headers
        )
        assert response.status_code == 201
        release = response.json()["data"]["release_id"]
        assert client.get("/api/v1/evaluations/" + release).status_code == 200
        assert (
            client.post(
                "/api/v1/admin/evaluations/" + release + "/publish", headers=headers
            ).status_code
            == 409
        )
        csrf = login(client).json()["data"]["csrf_token"]
        assert client.get("/api/v1/evaluations/" + release).status_code == 404
        assert client.get("/api/v1/evaluations").json()["data"] == []
