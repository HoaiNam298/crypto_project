"""Immutable pre-test freeze and once-published independent evaluation report."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010_evaluation_releases"
down_revision = "0009_backtest_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "evaluation_releases",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "dataset_version",
            sa.String(64),
            sa.ForeignKey("backtest_datasets.version"),
            nullable=False,
            unique=True,
        ),
        sa.Column("manifest", JSONB(), nullable=False),
        sa.Column("report", JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("""
        CREATE FUNCTION protect_evaluation_release() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' OR OLD.report IS NOT NULL THEN
                RAISE EXCEPTION 'immutable evaluation release';
            END IF;
            IF (to_jsonb(NEW)-ARRAY['report','published_at']) IS DISTINCT FROM
               (to_jsonb(OLD)-ARRAY['report','published_at']) OR
               NEW.report IS NULL OR NEW.published_at IS NULL THEN
                RAISE EXCEPTION 'immutable evaluation freeze';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_evaluation_release BEFORE UPDATE OR DELETE ON evaluation_releases
        FOR EACH ROW EXECUTE FUNCTION protect_evaluation_release();
    """)


def downgrade():
    op.drop_table("evaluation_releases")
    op.execute("DROP FUNCTION protect_evaluation_release()")
