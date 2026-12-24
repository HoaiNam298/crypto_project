from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MarketSymbol(Base):
    __tablename__ = "market_symbols"
    __table_args__ = (UniqueConstraint("exchange", "market", "symbol", name="uq_market_symbol"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exchange: Mapped[str] = mapped_column(String(20), default="BINANCE")
    market: Mapped[str] = mapped_column(String(30), default="USD_M_FUTURES")
    symbol: Mapped[str] = mapped_column(String(64))
    base_asset: Mapped[str] = mapped_column(String(40))
    quote_asset: Mapped[str] = mapped_column(String(20))
    contract_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(40))
    underlying_type: Mapped[str] = mapped_column(String(40))
    eligible: Mapped[bool] = mapped_column(Boolean)
    supported: Mapped[bool] = mapped_column(Boolean, default=False)
    tick_size: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    step_size: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    source_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_metadata: Mapped[dict] = mapped_column(JSONB)


class TickerSnapshot(Base):
    __tablename__ = "market_ticker_snapshots"
    __table_args__ = (
        UniqueConstraint("batch_id", "symbol_id", name="uq_ticker_batch_symbol"),
        CheckConstraint("last_price > 0 AND quote_volume >= 0", name="ck_ticker_values"),
        Index("ix_ticker_batch", "batch_id"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[UUID] = mapped_column(Uuid)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("market_symbols.id"))
    source_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_price: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    change_pct: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    quote_volume: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Candle(Base):
    __tablename__ = "candles"
    __table_args__ = (
        UniqueConstraint("symbol_id", "interval", "open_time", name="uq_candle_identity"),
        CheckConstraint(
            "open > 0 AND high > 0 AND low > 0 AND close > 0 AND volume >= 0 "
            "AND quote_volume >= 0 AND high >= open AND high >= close AND high >= low "
            "AND low <= open AND low <= close AND end_time > open_time",
            name="ck_candle_values",
        ),
        Index("ix_candle_time", "symbol_id", "interval", "open_time"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("market_symbols.id"))
    interval: Mapped[str] = mapped_column(String(5))
    open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    open: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    high: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    low: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    close: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    volume: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    quote_volume: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    source_hash: Mapped[str] = mapped_column(String(64))
    quality: Mapped[str] = mapped_column(String(20), default="VALID")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CandleCorrection(Base):
    __tablename__ = "candle_corrections"
    __table_args__ = (UniqueConstraint("candle_id", "incoming_hash", name="uq_correction_input"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candle_id: Mapped[int] = mapped_column(ForeignKey("candles.id"))
    incoming_hash: Mapped[str] = mapped_column(String(64))
    original_hash: Mapped[str] = mapped_column(String(64))
    incoming_values: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(30), default="PENDING_REVIEW")
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SyncState(Base):
    __tablename__ = "sync_states"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    status: Mapped[str] = mapped_column(String(30))
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(50))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)


class CurrentCandle(Base):
    __tablename__ = "current_candles"
    __table_args__ = (
        CheckConstraint(
            "open > 0 AND high >= open AND high >= close AND high >= low "
            "AND low > 0 AND low <= open AND low <= close AND close > 0 "
            "AND volume >= 0 AND quote_volume >= 0 AND end_time > open_time",
            name="ck_current_candle_values",
        ),
    )
    symbol_id: Mapped[int] = mapped_column(ForeignKey("market_symbols.id"), primary_key=True)
    interval: Mapped[str] = mapped_column(String(5), primary_key=True)
    open_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    open: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    high: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    low: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    close: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    volume: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    quote_volume: Mapped[Decimal] = mapped_column(Numeric(38, 18))
    source_event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_trade_id: Mapped[int] = mapped_column(BigInteger)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class StreamConnection(Base):
    __tablename__ = "stream_connections"
    stream_key: Mapped[str] = mapped_column(String(100), primary_key=True)
    state: Mapped[str] = mapped_column(String(30))
    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconnect_count: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(80))
