from datetime import UTC, datetime, timedelta

from alembic import command
from alembic.config import Config
from app.config import ROOT, Settings
from app.database import AppMetadata, WorkerHeartbeat
from app.main import create_app
from app.seed import seed
from app.worker import heartbeat, heartbeat_is_fresh
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session


def test_liveness_does_not_require_database_and_readiness_fails_safely():
    settings = Settings(postgres_port=1)
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
        assert response.headers["x-request-id"] == response.json()["request_id"]
        assert "password" not in response.text.lower()


def test_empty_db_is_not_ready(isolated_db):
    settings, _ = isolated_db
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/ready").status_code == 503


def test_migration_seed_worker_and_status(isolated_db):
    settings, engine = isolated_db
    config = Config(str(ROOT / "alembic.ini"))
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    seed(engine)
    seed(engine)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(AppMetadata)) == 1
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/ready").status_code == 200
        assert client.get("/api/v1/system/status").json()["data"]["worker"] == "waiting"
        heartbeat(engine)
        heartbeat(engine)
        assert heartbeat_is_fresh(engine)
        response = client.get("/api/v1/system/status")
        assert response.status_code == 200
        assert response.json()["data"]["worker"] == "ready"
        assert response.json()["data"]["market_data"] == "not_initialized"
        assert response.json()["meta"]["as_of"].endswith("+00:00")
        with engine.begin() as connection:
            assert connection.scalar(select(func.count()).select_from(WorkerHeartbeat)) == 1
            connection.execute(
                update(WorkerHeartbeat).values(
                    last_seen_at=datetime.now(UTC) - timedelta(minutes=1)
                )
            )
        assert client.get("/api/v1/system/status").json()["data"]["worker"] == "waiting"
        assert not heartbeat_is_fresh(engine)
    command.check(config)
    command.downgrade(config, "base")
    command.upgrade(config, "head")
