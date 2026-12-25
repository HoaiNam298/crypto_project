from alembic import context
from app.auth import models as auth_models  # noqa: F401
from app.backtests import models as backtest_models  # noqa: F401
from app.config import Settings
from app.database import Base, make_engine
from app.decisions import models as decision_models  # noqa: F401
from app.management import models as management_models  # noqa: F401
from app.market import models  # noqa: F401

target_metadata = Base.metadata


def run():
    engine = make_engine(Settings())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run()
