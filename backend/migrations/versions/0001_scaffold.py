"""Initial operational schema. No fabricated market data or accounts."""

import sqlalchemy as sa
from alembic import op

revision = "0001_scaffold"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_metadata",
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("value", sa.String(200), nullable=False),
    )
    op.create_table(
        "worker_heartbeats",
        sa.Column("service", sa.String(80), primary_key=True),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade():
    op.drop_table("worker_heartbeats")
    op.drop_table("app_metadata")
