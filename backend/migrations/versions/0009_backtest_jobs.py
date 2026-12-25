"""Pinned backtest inputs, private runs and immutable samples."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0009_backtest_jobs"
down_revision = "0008_enable_eth_analysis"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "backtest_datasets",
        sa.Column("version", sa.String(64), primary_key=True),
        sa.Column("manifest", JSONB(), nullable=False),
        sa.Column("ready", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "backtest_candles",
        sa.Column(
            "dataset_version",
            sa.String(64),
            sa.ForeignKey("backtest_datasets.version"),
            primary_key=True,
        ),
        sa.Column("symbol", sa.String(20), primary_key=True),
        sa.Column("interval", sa.String(5), primary_key=True),
        sa.Column("end_time", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("data", JSONB(), nullable=False),
    )
    op.create_table(
        "backtest_runs",
        sa.Column("id", UUID(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id"), nullable=False, unique=True),
        sa.Column(
            "dataset_version",
            sa.String(64),
            sa.ForeignKey("backtest_datasets.version"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(80), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("provenance", JSONB(), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("counters", JSONB(), nullable=False),
        sa.Column("report", JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("owner_id", "idempotency_key", name="uq_backtest_request"),
    )
    op.create_index("ix_backtest_runs_owner_id", "backtest_runs", ["owner_id"])
    op.create_table(
        "backtest_samples",
        sa.Column("run_id", UUID(), sa.ForeignKey("backtest_runs.id"), primary_key=True),
        sa.Column("as_of", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("payload", JSONB(), nullable=False),
    )
    op.execute("""
        CREATE FUNCTION protect_backtest_dataset() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'immutable dataset'; END IF;
            IF NOT OLD.ready AND NEW.ready AND
               (to_jsonb(NEW)-'ready') = (to_jsonb(OLD)-'ready') THEN RETURN NEW; END IF;
            RAISE EXCEPTION 'immutable dataset';
        END $$;
        CREATE TRIGGER immutable_backtest_dataset BEFORE UPDATE OR DELETE ON backtest_datasets
        FOR EACH ROW EXECUTE FUNCTION protect_backtest_dataset();
        CREATE FUNCTION protect_backtest_candle() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'immutable dataset candle'; END IF;
            IF NOT EXISTS (SELECT 1 FROM backtest_datasets
                           WHERE version=NEW.dataset_version AND NOT ready) THEN
                RAISE EXCEPTION 'dataset is already pinned';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_backtest_candle
        BEFORE INSERT OR UPDATE OR DELETE ON backtest_candles
        FOR EACH ROW EXECUTE FUNCTION protect_backtest_candle();
        CREATE FUNCTION protect_backtest_sample() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'immutable backtest sample'; END $$;
        CREATE TRIGGER immutable_backtest_sample BEFORE UPDATE OR DELETE ON backtest_samples
        FOR EACH ROW EXECUTE FUNCTION protect_backtest_sample();
        CREATE FUNCTION protect_backtest_run() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'immutable backtest run'; END IF;
            IF (to_jsonb(NEW)-ARRAY['progress','counters','report']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['progress','counters','report']) OR OLD.report IS NOT NULL THEN
                RAISE EXCEPTION 'immutable backtest run';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_backtest_run BEFORE UPDATE OR DELETE ON backtest_runs
        FOR EACH ROW EXECUTE FUNCTION protect_backtest_run();
    """)


def downgrade():
    for table in ("backtest_samples", "backtest_runs", "backtest_candles", "backtest_datasets"):
        op.drop_table(table)
    for function in (
        "protect_backtest_run",
        "protect_backtest_sample",
        "protect_backtest_candle",
        "protect_backtest_dataset",
    ):
        op.execute(f"DROP FUNCTION {function}()")
