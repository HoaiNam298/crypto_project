"""Enable the previously unsupported ETH context without changing BTC admin flags."""

from alembic import op

revision = "0008_enable_eth_analysis"
down_revision = "0007_session_auth"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE market_symbols SET supported=true
        WHERE exchange='BINANCE' AND market='USD_M_FUTURES' AND symbol='ETHUSDT'
          AND eligible=true AND status='TRADING'
          AND contract_type='PERPETUAL' AND quote_asset='USDT'
    """)


def downgrade():
    op.execute("""
        UPDATE market_symbols SET supported=false
        WHERE exchange='BINANCE' AND market='USD_M_FUTURES' AND symbol='ETHUSDT'
    """)
