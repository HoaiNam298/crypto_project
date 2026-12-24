from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from app.config import ROOT, Settings
from app.database import make_engine
from sqlalchemy import create_engine, text


@pytest.fixture
def isolated_db(monkeypatch):
    """Create/drop only a uniquely named test DB, never the development DB."""
    settings = Settings()
    name = f"t04_test_{uuid4().hex}"
    admin = create_engine(
        settings.database_url.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    monkeypatch.setenv("POSTGRES_DB", name)
    test_settings = Settings()
    engine = make_engine(test_settings)
    try:
        yield test_settings, engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def migrated_db(isolated_db):
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    return isolated_db
