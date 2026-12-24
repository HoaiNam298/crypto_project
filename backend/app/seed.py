from sqlalchemy.dialects.postgresql import insert

from app.config import Settings
from app.database import AppMetadata, make_engine


def seed(engine):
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
        print("Development metadata seeded. No users or market records created.")
    finally:
        engine.dispose()
