"""Persist source metadata, ticker batches, closed candles and sync evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_market_data"
down_revision = "0001_scaffold"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "market_symbols",
        sa.Column("id", sa.Integer, primary_key=True),
        *[
            sa.Column(name, sa.String(size), nullable=False)
            for name, size in [
                ("exchange", 20),
                ("market", 30),
                ("symbol", 64),
                ("base_asset", 40),
                ("quote_asset", 20),
                ("contract_type", 40),
                ("status", 40),
                ("underlying_type", 40),
            ]
        ],
        sa.Column("eligible", sa.Boolean, nullable=False),
        sa.Column("supported", sa.Boolean, nullable=False),
        sa.Column("tick_size", sa.Numeric(38, 18), nullable=False),
        sa.Column("step_size", sa.Numeric(38, 18), nullable=False),
        sa.Column("source_as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_metadata", postgresql.JSONB, nullable=False),
        sa.UniqueConstraint("exchange", "market", "symbol", name="uq_market_symbol"),
    )
    op.create_table(
        "market_ticker_snapshots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("symbol_id", sa.Integer, sa.ForeignKey("market_symbols.id"), nullable=False),
        sa.Column("source_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_open_time", sa.DateTime(timezone=True), nullable=False),
        *[
            sa.Column(n, sa.Numeric(38, 18), nullable=False)
            for n in ["last_price", "change_pct", "quote_volume"]
        ],
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("batch_id", "symbol_id", name="uq_ticker_batch_symbol"),
        sa.CheckConstraint("last_price > 0 AND quote_volume >= 0", name="ck_ticker_values"),
    )
    op.create_index("ix_ticker_batch", "market_ticker_snapshots", ["batch_id"])
    op.create_table(
        "candles",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("symbol_id", sa.Integer, sa.ForeignKey("market_symbols.id"), nullable=False),
        sa.Column("interval", sa.String(5), nullable=False),
        sa.Column("open_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        *[
            sa.Column(n, sa.Numeric(38, 18), nullable=False)
            for n in ["open", "high", "low", "close", "volume", "quote_volume"]
        ],
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("quality", sa.String(20), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("symbol_id", "interval", "open_time", name="uq_candle_identity"),
        sa.CheckConstraint(
            "open > 0 AND high > 0 AND low > 0 AND close > 0 AND volume >= 0 "
            "AND quote_volume >= 0 AND high >= open AND high >= close AND high >= low "
            "AND low <= open AND low <= close AND end_time > open_time",
            name="ck_candle_values",
        ),
    )
    op.create_index("ix_candle_time", "candles", ["symbol_id", "interval", "open_time"])
    op.create_table(
        "candle_corrections",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("candle_id", sa.Integer, sa.ForeignKey("candles.id"), nullable=False),
        sa.Column("incoming_hash", sa.String(64), nullable=False),
        sa.Column("original_hash", sa.String(64), nullable=False),
        sa.Column("incoming_values", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column(
            "detected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("candle_id", "incoming_hash", name="uq_correction_input"),
    )
    op.create_table(
        "sync_states",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("source_as_of", sa.DateTime(timezone=True)),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("watermark", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(50)),
        sa.Column("details", postgresql.JSONB, nullable=False),
    )


def downgrade():
    for name in [
        "sync_states",
        "candle_corrections",
        "candles",
        "market_ticker_snapshots",
        "market_symbols",
    ]:
        op.drop_table(name)
