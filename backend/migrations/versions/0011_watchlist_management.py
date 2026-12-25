"""Private watchlists, immutable version deployments and administration audit."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_watchlist_management"
down_revision = "0010_evaluation_releases"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "jobs", sa.Column("retry_limit", sa.Integer(), nullable=False, server_default="3")
    )
    op.create_check_constraint(
        "ck_job_retry_limit", "jobs", "retry_limit >= 1 AND retry_limit <= 12"
    )
    op.create_table(
        "watchlist_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("symbol_id", sa.Integer(), sa.ForeignKey("market_symbols.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("owner_id", "symbol_id", name="uq_watchlist_owner_symbol"),
    )
    op.create_index("ix_watchlist_items_owner_id", "watchlist_items", ["owner_id"])
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("before", JSONB(), nullable=True),
        sa.Column("after", JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "strategy_revisions",
        sa.Column(
            "version_key", sa.String(80), sa.ForeignKey("analysis_versions.key"), primary_key=True
        ),
        sa.Column(
            "template_key", sa.String(80), sa.ForeignKey("analysis_versions.key"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "version_activations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slot", sa.String(20), nullable=False),
        sa.Column(
            "previous_key", sa.String(80), sa.ForeignKey("analysis_versions.key"), nullable=False
        ),
        sa.Column(
            "version_key", sa.String(80), sa.ForeignKey("analysis_versions.key"), nullable=False
        ),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_version_activations_slot", "version_activations", ["slot"])
    op.create_index(
        "ix_version_activations_effective_from", "version_activations", ["effective_from"]
    )
    op.execute("""
        CREATE FUNCTION protect_management_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'immutable management history'; END $$;
    """)
    for table in ("audit_logs", "strategy_revisions", "version_activations"):
        op.execute(
            f"CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION protect_management_history()"
        )


def downgrade():
    for table in ("version_activations", "strategy_revisions", "audit_logs", "watchlist_items"):
        op.drop_table(table)
    op.execute("DROP FUNCTION protect_management_history()")
    op.drop_constraint("ck_job_retry_limit", "jobs", type_="check")
    op.drop_column("jobs", "retry_limit")
