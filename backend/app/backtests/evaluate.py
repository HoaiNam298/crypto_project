"""Run the predeclared T16 cohort via the normal durable queue and quotas."""

import argparse
import json
import time
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.backtests.models import BacktestRun, EvaluationRelease
from app.backtests.releases import evaluation_key, freeze_release, frozen_code, publish_release
from app.backtests.routes import BacktestRequest
from app.backtests.service import create_run
from app.config import ROOT, Settings
from app.database import Job, make_engine


def write_once(path, value):
    if path.exists():
        if json.loads(path.read_text(encoding="utf8")) != value:
            raise ValueError("EVALUATION_EXPORT_ALREADY_EXISTS_WITH_DIFFERENT_CONTENT")
        return
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def execute(engine, settings, owner_id, dataset_version, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    code = frozen_code()
    source_files = (
        set(code["source"])
        | set(code["support"])
        | {"backend/experiments/dataset_v1.json", "backend/experiments/dataset_v1.manifest.json"}
    )
    archive_path = output / "source.zip"
    if not archive_path.exists():
        with ZipFile(archive_path, "x", ZIP_DEFLATED) as archive:
            for filename in sorted(source_files):
                archive.write(ROOT / filename, filename)
    with ZipFile(archive_path) as archive:
        for filename in source_files:
            if archive.read(filename).replace(b"\r\n", b"\n") != (
                ROOT / filename
            ).read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError("FROZEN_SOURCE_ARCHIVE_DIFFERS")
    release_id = freeze_release(engine, owner_id, dataset_version)
    with Session(engine) as session:
        release = session.get(EvaluationRelease, release_id)
        manifest = release.manifest
        freeze = dict(id=release_id, created_at=release.created_at.isoformat(), manifest=manifest)
    write_once(output / "freeze.json", freeze)
    print(f"Frozen release {release_id}", flush=True)
    scopes = [(s, False) for s in manifest["scopes"]] + [(manifest["reproduction"], True)]
    for scope, repeat in scopes:
        request = BacktestRequest(
            dataset_version=dataset_version,
            release_id=release_id,
            idempotency_key=evaluation_key(release_id, **scope, repeat=repeat),
            **scope,
        )
        run_id = create_run(engine, settings, owner_id, request)
        last_log = 0
        while True:
            with Session(engine) as session:
                run = session.get(BacktestRun, run_id)
                job = session.get(Job, run.job_id)
                status, progress, total = job.status, run.progress, run.config["total"]
            if time.monotonic() - last_log >= 10 or status in {"SUCCESS", "FAILED", "CANCELED"}:
                label = "reproduction" if repeat else scope["split"]
                print(
                    f"{label} {scope['symbol']}/{scope['interval']} {status} {progress}/{total}",
                    flush=True,
                )
                last_log = time.monotonic()
            if status == "SUCCESS":
                break
            if status in {"FAILED", "CANCELED"}:
                raise ValueError("FROZEN_EVALUATION_RUN_FAILED_OR_CANCELED")
            time.sleep(1)
    report = publish_release(engine, owner_id, release_id)
    write_once(output / "report.json", report)
    with Session(engine) as session:
        release = session.get(EvaluationRelease, release_id)
        write_once(
            output / "publication.json",
            dict(
                release_id=release_id,
                report_digest=report["report_digest"],
                published_at=release.published_at.isoformat(),
            ),
        )
    print(f"Published report {report['report_digest']}", flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    settings = Settings()
    engine = make_engine(settings)
    try:
        with Session(engine) as session:
            owner_id = session.scalar(
                select(User.id).where(
                    User.email == settings.auth_seed_admin_email.strip().lower(),
                    User.role == "ADMIN",
                    User.is_active.is_(True),
                )
            )
        if owner_id is None:
            raise ValueError("CONFIGURED_ADMIN_REQUIRED")
        receipt = json.loads((ROOT / "backend/experiments/dataset_v1.manifest.json").read_text())
        execute(engine, settings, owner_id, receipt["data_version"], args.output)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
