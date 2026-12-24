from sqlalchemy.dialects.postgresql import insert

from app.auth.service import seed_users
from app.config import Settings
from app.database import AppMetadata, make_engine
from app.decisions.versions import seed_versions


def seed(engine, settings=None):
    seed_versions(engine)
    seed_users(engine, settings or Settings())
    with engine.begin() as connection:
        connection.execute(
            insert(AppMetadata)
            .values(key="scaffold_version", value="t04")
            .on_conflict_do_nothing(index_elements=["key"])
        )


if __name__ == "__main__":
    engine = make_engine(Settings())
    try:
        seed(engine)
        print("Development metadata and configured accounts seeded. No market records created.")
    finally:
        engine.dispose()
